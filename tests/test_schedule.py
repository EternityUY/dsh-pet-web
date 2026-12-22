"""Focused regression tests for the deterministic schedule and night chain."""

from __future__ import annotations

import sqlite3
import tempfile
import time
import unittest
from datetime import date, datetime
from pathlib import Path

from backend import animations
from backend.config import Config, HeadWindowAppConfig, night_window
from backend.db import Database
from backend.memes import MemePool
from backend.schedule import ScheduleEngine
from backend.sentences import SentencePool

ROOT = Path(__file__).resolve().parents[1]


class FakeLLM:
    available = False

    async def generate(self, *args, **kwargs):  # pragma: no cover - not used
        raise RuntimeError("LLM not configured in tests")

    async def complete(self, *args, **kwargs):  # pragma: no cover - not used
        raise RuntimeError("LLM not configured in tests")


class ScheduleTestBase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.config = Config()
        self.config.night.enabled = True
        self.tempdir = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tempdir.name) / "pet.db")
        self.memes = MemePool(ROOT / "assets" / "memes", self.config.memes)
        self.sentences = SentencePool.load(ROOT / "content" / "sentences.json")
        self.clock = [datetime(2026, 12, 22, 0, 0)]
        self.active = True
        self.engine = ScheduleEngine(
            self.config,
            self.db,
            self.memes,
            self.sentences,
            FakeLLM(),
            has_active_client=lambda: self.active,
            on_message=lambda message: None,
            on_animation=lambda *args: None,
            now_func=lambda: self.clock[0],
        )
        await self.engine.start()

    async def asyncTearDown(self) -> None:
        await self.engine.stop()
        self.db.close()
        self.tempdir.cleanup()

    async def tick(self, value: datetime) -> None:
        self.clock[0] = value
        await self.engine.tick(value)


class NightScheduleTests(ScheduleTestBase):
    async def test_weekend_wake_uses_weekend_end(self) -> None:
        friday = night_window(date(2026, 12, 25), self.config.night)
        saturday = night_window(date(2026, 12, 26), self.config.night)
        self.assertEqual(friday[1], datetime(2026, 12, 25, 7, 40))
        self.assertEqual(saturday[1], datetime(2026, 12, 26, 12, 0))

    async def test_night_chain_flips_state_and_sends_goodnight(self) -> None:
        await self.tick(datetime(2026, 12, 22, 0, 0))
        self.assertTrue(self.engine.night_active)
        self.assertFalse(self.engine.muted)
        self.assertFalse(self.engine.sleeping)
        message = self.db.latest_assistant()
        self.assertIsNotNone(message)
        self.assertEqual(message["kind"], "whisper")

        await self.tick(datetime(2026, 12, 22, 0, 5, 20))
        self.assertTrue(self.engine.muted)
        self.assertTrue(self.engine.sleeping)

    async def test_ambient_occurrence_is_skipped_during_night(self) -> None:
        occurrence, created = self.engine.request_event(
            definition_id="system.ambient_action",
            origin="ambient",
            scheduled_at=datetime(2026, 12, 22, 0, 0),
            occurrence_key="ambient:night-check",
        )
        self.assertTrue(created)
        await self.tick(datetime(2026, 12, 22, 0, 0))
        skipped = self.db.get_occurrence(occurrence["id"])
        self.assertEqual(skipped["status"], "skipped")
        self.assertEqual(skipped["skip_reason"], "night")

    async def test_safety_reply_bypasses_disturb_cooldown(self) -> None:
        await self.tick(datetime(2026, 12, 22, 0, 2))
        self.config.night.disturb_cooldown_sec = 10**9
        self.assertIsNotNone(self.engine.disturb("click"))
        safe = self.engine.disturb("chat", text="我很难受，救命")
        self.assertIsNotNone(safe)
        self.assertIsNone(safe["action"])
        self.assertIn(safe["content"], self.engine.sentences.safe_replies)

    async def test_disturb_delays_pending_mute_start(self) -> None:
        await self.tick(datetime(2026, 12, 22, 0, 2))
        reply = self.engine.disturb("click")
        self.assertIsNotNone(reply)
        self.assertEqual(reply["kind"], "chat")
        pending = self.db.pending_occurrences(definition_id="system.mute_start")
        scheduled = [
            item["scheduled_local"]
            for item in pending
            if "2026-12-22" in item["scheduled_local"]
        ]
        self.assertEqual(scheduled, ["2026-12-22T00:12:00"])

    async def test_planner_prepares_tomorrow_at_2300(self) -> None:
        clock = datetime(2026, 12, 21, 23, 0)
        tempdir = tempfile.TemporaryDirectory()
        db = Database(Path(tempdir.name) / "fresh.db")
        engine = ScheduleEngine(
            self.config,
            db,
            self.memes,
            self.sentences,
            FakeLLM(),
            has_active_client=lambda: True,
            on_message=lambda message: None,
            on_animation=lambda *args: None,
            now_func=lambda: clock,
        )
        await engine.start()
        try:
            occurrences = db.occurrences_between(
                datetime(2026, 12, 22, 0, 0).timestamp(),
                datetime(2026, 12, 23, 0, 0).timestamp(),
                limit=100,
            )
            keys = {item["occurrence_key"] for item in occurrences}
            self.assertIn("system.goodnight:2026-12-22T00:00", keys)
            self.assertIn("system.goodmorning:2026-12-22T07:40", keys)
        finally:
            await engine.stop()
            db.close()
            tempdir.cleanup()


class ReminderTests(ScheduleTestBase):
    async def test_missed_reminder_creates_one_resend(self) -> None:
        await self.tick(datetime(2026, 12, 21, 15, 0))
        created = self.engine.tool_call(
            "schedule_create_event",
            {
                "title": "喝水",
                "action": "reminder",
                "text": "该喝水了",
                "at": "2026-12-21T15:10",
            },
        )
        self.assertTrue(created["ok"])
        self.active = False
        await self.tick(datetime(2026, 12, 21, 15, 12))
        self.active = True
        await self.tick(datetime(2026, 12, 21, 15, 20))
        definition_id = created["definition_id"]
        all_occurrences = self.db.occurrences_between(
            datetime(2026, 12, 21, 15, 0).timestamp(),
            datetime(2026, 12, 21, 16, 0).timestamp(),
            limit=20,
        )
        own = [
            item
            for item in all_occurrences
            if item["definition_id"] == definition_id
        ]
        resends = [
            item for item in own if item["occurrence_key"].endswith(":resend")
        ]
        self.assertEqual(len(resends), 1)
        self.assertEqual(resends[0]["status"], "done")
        self.assertIsNotNone(resends[0]["message_id"])


class ScheduleSnapshotTests(ScheduleTestBase):
    async def test_snapshot_groups_all_events_by_date(self) -> None:
        await self.tick(datetime(2026, 12, 21, 15, 0))
        created = self.engine.tool_call(
            "schedule_create_event",
            {
                "title": "喝水",
                "action": "reminder",
                "text": "该喝水了",
                "at": "2026-12-21T15:10",
            },
        )
        self.assertTrue(created["ok"])
        snapshot = self.engine.schedule_snapshot(
            date(2026, 12, 21), date(2026, 12, 22)
        )
        self.assertEqual(snapshot["start"], "2026-12-21")
        self.assertEqual(snapshot["end"], "2026-12-22")
        self.assertEqual(snapshot["today"], "2026-12-21")
        days = {day["date"]: day for day in snapshot["days"]}
        self.assertEqual(set(days), {"2026-12-21", "2026-12-22"})

        reminders = [
            event
            for event in days["2026-12-21"]["events"]
            if event["action"] == "reminder"
        ]
        self.assertEqual(len(reminders), 1)
        self.assertEqual(reminders[0]["time"], "15:10")
        self.assertEqual(reminders[0]["text"], "该喝水了")
        self.assertFalse(reminders[0]["internal"])

        self.assertTrue(
            any(event["internal"] for event in days["2026-12-21"]["events"])
        )
        self.assertTrue(
            any(
                event["action"] == "night.enter"
                for event in days["2026-12-22"]["events"]
            )
        )


class ToolTests(ScheduleTestBase):
    async def test_recurring_create_starts_at_next_occurrence(self) -> None:
        await self.tick(datetime(2026, 12, 21, 16, 0))
        rejected = self.engine.tool_call(
            "schedule_create_event",
            {
                "title": "晨间提醒",
                "action": "reminder",
                "text": "该起床了",
                "repeat": "daily",
                "time": "09:00",
                "until": "2026-12-21",
            },
        )
        self.assertEqual(rejected["error"], "time_in_past")
        created = self.engine.tool_call(
            "schedule_create_event",
            {
                "title": "晨间提醒",
                "action": "reminder",
                "text": "该起床了",
                "repeat": "daily",
                "time": "09:00",
                "until": "2026-12-23",
            },
        )
        self.assertTrue(created["ok"])
        dates = sorted(
            {
                item["scheduled_local"][:10]
                for item in self.db.pending_occurrences(
                    definition_id=created["definition_id"]
                )
            }
        )
        self.assertEqual(dates, ["2026-12-22", "2026-12-23"])

    async def test_model_create_requires_until_and_deduplicates(self) -> None:
        await self.tick(datetime(2026, 12, 21, 15, 0))
        missing = self.engine.tool_call(
            "schedule_create_event",
            {
                "title": "喝水",
                "action": "reminder",
                "text": "喝水",
                "repeat": "daily",
                "time": "16:00",
            },
        )
        self.assertEqual(missing["error"], "until_required")
        arguments = {
            "title": "喝水",
            "action": "reminder",
            "text": "喝水",
            "repeat": "daily",
            "time": "16:00",
            "until": "2026-12-25",
        }
        first = self.engine.tool_call("schedule_create_event", arguments)
        second = self.engine.tool_call("schedule_create_event", arguments)
        self.assertTrue(first["ok"])
        self.assertEqual(second["error"], "duplicate_event")

    async def test_night_event_chain_is_not_model_editable(self) -> None:
        result = self.engine.tool_call(
            "schedule_cancel_event",
            {"definition_id": "system.goodnight", "scope": "series"},
        )
        self.assertEqual(result["error"], "protected_event")


class OriginMigrationTests(unittest.TestCase):
    """Old ledgers gain origin without losing existing rows."""

    def test_old_table_gets_origin_and_single_pending_ambient_index(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            path = Path(tempdir) / "legacy.db"
            conn = sqlite3.connect(path)
            conn.execute(
                """
                CREATE TABLE event_occurrences (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    definition_id TEXT NOT NULL,
                    occurrence_key TEXT NOT NULL UNIQUE,
                    scheduled_at REAL NOT NULL,
                    scheduled_local TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'planned',
                    prepared_text TEXT,
                    prepared_meme TEXT,
                    prepared_payload TEXT,
                    message_id INTEGER,
                    skip_reason TEXT,
                    error TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.commit()
            conn.close()

            db = Database(path)
            try:
                columns = {
                    row["name"]
                    for row in db._conn.execute(
                        "PRAGMA table_info(event_occurrences)"
                    ).fetchall()
                }
                self.assertIn("origin", columns)
                indexes = {
                    row["name"]
                    for row in db._conn.execute(
                        "PRAGMA index_list(event_occurrences)"
                    ).fetchall()
                }
                self.assertIn("idx_occurrences_ambient_pending", indexes)

                now = time.time()
                db._conn.execute(
                    """
                    INSERT INTO event_occurrences(
                        definition_id, occurrence_key, origin, scheduled_at,
                        scheduled_local, status, created_at, updated_at
                    ) VALUES (?, ?, 'ambient', ?, ?, 'ready', ?, ?)
                    """,
                    ("system.window_open", "ambient:one", now, "2026-12-21T15:00", now, now),
                )
                with self.assertRaises(sqlite3.IntegrityError):
                    db._conn.execute(
                        """
                        INSERT INTO event_occurrences(
                            definition_id, occurrence_key, origin, scheduled_at,
                            scheduled_local, status, created_at, updated_at
                        ) VALUES (?, ?, 'ambient', ?, ?, 'planned', ?, ?)
                        """,
                        ("system.window_open", "ambient:two", now, "2026-12-21T15:00", now, now),
                    )
                db._conn.commit()
            finally:
                db.close()


class UnifiedEventTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.config = Config()
        self.config.night.enabled = False
        self.config.pet.random_action_enabled = True
        self.config.pet.whisper_enabled = False
        self.config.pet.random_action_min_sec = 5
        self.config.pet.random_action_max_sec = 5
        self.config.pet.schedule_browse_chance = 1.0
        self.config.pet.wallpaper_change_chance = 0.0
        self.config.pet.headwindow_chance = 0.0
        self.config.headwindow.enabled = True
        self.tempdir = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tempdir.name) / "pet.db")
        self.memes = MemePool(ROOT / "assets" / "memes", self.config.memes)
        self.sentences = SentencePool.load(ROOT / "content" / "sentences.json")
        self.clock = [datetime(2026, 12, 21, 15, 0)]
        self.active = True
        self.visible = True
        self.ready = True
        self.engine = self._make_engine()
        await self.engine.start()

    def _make_engine(self) -> ScheduleEngine:
        return ScheduleEngine(
            self.config,
            self.db,
            self.memes,
            self.sentences,
            FakeLLM(),
            has_active_client=lambda: self.active,
            has_ready_client=lambda: self.ready,
            has_visible_client=lambda: self.visible,
            on_message=lambda message: None,
            on_animation=lambda *args: None,
            now_func=lambda: self.clock[0],
        )

    async def asyncTearDown(self) -> None:
        await self.engine.stop()
        self.db.close()
        self.tempdir.cleanup()

    async def tick(self, value: datetime) -> None:
        self.clock[0] = value
        await self.engine.tick(value)

    def pending_ambient(self) -> list[dict]:
        return self.db.pending_occurrences(origin="ambient")

    async def test_ambient_execution_skips_if_ready_disappears(self) -> None:
        await self.tick(datetime(2026, 12, 21, 15, 0, 6))
        pending = self.pending_ambient()
        self.assertEqual(len(pending), 1)
        self.ready = False
        await self.tick(datetime(2026, 12, 21, 15, 0, 9))
        skipped = self.db.get_occurrence(pending[0]["id"])
        self.assertEqual(skipped["status"], "skipped")
        self.assertEqual(skipped["skip_reason"], "no_ready_client")
        self.assertIsNone(self.engine.latest_window)

    async def test_ambient_waits_for_visible_ready_client_then_runs(self) -> None:
        self.ready = False
        await self.tick(datetime(2026, 12, 21, 15, 0, 6))
        self.assertEqual(self.pending_ambient(), [])

        self.ready = True
        await self.tick(datetime(2026, 12, 21, 15, 0, 7))
        pending = self.pending_ambient()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["definition_id"], "system.window_open")
        self.assertEqual(pending[0]["action"], "window.open")
        self.assertEqual(pending[0]["origin"], "ambient")

        await self.tick(datetime(2026, 12, 21, 15, 0, 9))
        self.assertIsNotNone(self.engine.latest_window)
        self.assertEqual(self.engine.latest_window["app_id"], "schedule-notebook")
        done = self.db.get_occurrence(pending[0]["id"])
        self.assertEqual(done["status"], "done")

    async def test_ambient_chain_continues_after_terminal_state(self) -> None:
        await self.tick(datetime(2026, 12, 21, 15, 0, 6))
        first = self.pending_ambient()
        self.assertEqual(len(first), 1)
        await self.tick(datetime(2026, 12, 21, 15, 0, 9))
        self.assertIsNotNone(self.engine.latest_window)
        self.assertEqual(
            self.db.get_occurrence(first[0]["id"])["status"],
            "done",
        )

        # Next ambient is generated from the terminal anchor plus one interval.
        await self.tick(datetime(2026, 12, 21, 15, 0, 13))
        self.assertEqual(self.pending_ambient(), [])
        await self.tick(datetime(2026, 12, 21, 15, 0, 19))
        second = self.pending_ambient()
        self.assertEqual(len(second), 1)
        self.assertNotEqual(second[0]["id"], first[0]["id"])

    async def test_debug_window_bypasses_ready_but_requires_active_client(self) -> None:
        self.active = True
        self.ready = False
        self.config.pet.random_action_enabled = False
        result = self.engine.request_debug_event(kind="browse", delay_sec=0)
        self.assertTrue(result["ok"])
        self.assertEqual(result["occurrence"]["origin"], "debug")
        await self.tick(datetime(2026, 12, 21, 15, 0))
        self.assertIsNotNone(self.engine.latest_window)
        self.assertEqual(self.engine.latest_window["app_id"], "schedule-notebook")

        self.active = False
        self.engine.latest_window = None
        result = self.engine.request_debug_event(kind="browse", delay_sec=0)
        self.assertTrue(result["ok"])
        await self.tick(datetime(2026, 12, 21, 15, 0, 1))
        self.assertIsNone(self.engine.latest_window)
        skipped = self.db.get_occurrence(result["occurrence"]["id"])
        self.assertEqual(skipped["status"], "skipped")
        self.assertEqual(skipped["skip_reason"], "no_client")

    async def test_debug_window_can_pick_a_random_configured_app(self) -> None:
        self.config.pet.random_action_enabled = False
        self.config.headwindow.apps.append(
            HeadWindowAppConfig(
                id="retro-pong",
                title="复古乒乓",
                kind="game",
                source="web/games/retro-pong/index.html",
            )
        )
        result = self.engine.request_debug_event(kind="window", delay_sec=0)
        self.assertTrue(result["ok"])
        occurrence = self.db.get_occurrence(result["occurrence"]["id"])
        self.assertEqual(
            occurrence["prepared_payload"]["app_id"],
            "retro-pong",
        )
        await self.tick(datetime(2026, 12, 21, 15, 0))
        self.assertEqual(self.engine.latest_window["app_id"], "retro-pong")

    async def test_headwindow_activity_defaults_and_override(self) -> None:
        game = HeadWindowAppConfig(
            id="g", kind="game", source="web/games/retro-pong/index.html"
        )
        music = HeadWindowAppConfig(
            id="m", kind="music", source="content/media/theme.wav"
        )
        video = HeadWindowAppConfig(
            id="v", kind="video", source="content/media/clip.mp4"
        )
        webpage = HeadWindowAppConfig(
            id="w", kind="web", source="https://example.com/"
        )
        focused = HeadWindowAppConfig(
            id="f",
            kind="iframe",
            activity="focus",
            source="https://example.com/",
        )
        inferred = HeadWindowAppConfig(
            id="i", kind="media", source="content/media/theme.mp3"
        )
        self.assertEqual(game.kind, "iframe")
        self.assertEqual(game.activity, "game")
        self.assertEqual(music.kind, "media")
        self.assertEqual(music.media_type, "audio")
        self.assertEqual(music.activity, "music")
        self.assertEqual(video.kind, "media")
        self.assertEqual(video.media_type, "video")
        self.assertEqual(video.activity, "video")
        self.assertEqual(webpage.kind, "iframe")
        self.assertEqual(webpage.activity, "")
        self.assertEqual(focused.activity, "focus")
        self.assertEqual(inferred.activity, "music")
        self.assertEqual(game.public()["activity"], "game")

    async def test_window_open_adds_activity_animation(self) -> None:
        self.config.headwindow.apps.extend(
            [
                HeadWindowAppConfig(
                    id="game-app",
                    title="Game",
                    kind="game",
                    source="web/games/retro-pong/index.html",
                ),
                HeadWindowAppConfig(
                    id="music-app",
                    title="Music",
                    kind="music",
                    source="content/media/theme.wav",
                ),
                HeadWindowAppConfig(
                    id="video-app",
                    title="Video",
                    kind="video",
                    source="content/media/clip.mp4",
                ),
            ]
        )
        cases = [
            ("game-app", "game"),
            ("music-app", "music"),
            ("video-app", "video"),
        ]
        for second, (app_id, expected_activity) in enumerate(cases):
            result = self.engine.request_debug_event(
                kind="window", app_id=app_id, delay_sec=0
            )
            self.assertTrue(result["ok"])
            await self.tick(datetime(2026, 12, 21, 15, 0, second))
            window = self.engine.latest_window
            self.assertEqual(window["app_id"], app_id)
            self.assertIn(
                window["animation"],
                animations.ACTIVITY_ACTIONS[expected_activity],
            )
            occurrence = self.db.get_occurrence(result["occurrence"]["id"])
            self.assertEqual(
                occurrence["prepared_payload"]["animation"],
                window["animation"],
            )

    async def test_schedule_window_has_no_activity_animation(self) -> None:
        result = self.engine.request_debug_event(kind="browse", delay_sec=0)
        self.assertTrue(result["ok"])
        await self.tick(datetime(2026, 12, 21, 15, 0))
        self.assertEqual(self.engine.latest_window["app_id"], "schedule-notebook")
        self.assertIsNone(self.engine.latest_window["animation"])

    async def test_debug_random_window_requires_an_enabled_custom_app(self) -> None:
        self.config.headwindow.enabled = True
        self.config.headwindow.apps.clear()
        result = self.engine.request_debug_event(kind="window", delay_sec=0)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "no_window_app")

    async def test_debug_music_and_video_pick_matching_media_apps(self) -> None:
        self.config.headwindow.apps.extend(
            [
                HeadWindowAppConfig(
                    id="demo-music",
                    kind="music",
                    source="content/media/retro-theme.wav",
                ),
                HeadWindowAppConfig(
                    id="demo-video",
                    kind="video",
                    source="content/media/retro-pong-demo.webm",
                ),
            ]
        )
        for kind, expected in (("music", "demo-music"), ("video", "demo-video")):
            result = self.engine.request_debug_event(kind=kind, delay_sec=0)
            self.assertTrue(result["ok"])
            occurrence = self.db.get_occurrence(result["occurrence"]["id"])
            self.assertEqual(occurrence["prepared_payload"]["app_id"], expected)

    async def test_debug_music_requires_an_audio_app(self) -> None:
        self.config.headwindow.apps.clear()
        result = self.engine.request_debug_event(kind="music", delay_sec=0)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "no_music_app")

    async def test_auto_discovers_local_media_files(self) -> None:
        self.config.headwindow.apps.clear()
        self.config.root = Path(self.tempdir.name)
        media_dir = self.config.root / "content" / "media"
        media_dir.mkdir(parents=True)
        (media_dir / "song.mp3").write_bytes(b"not-real-mp3")
        (media_dir / "clip.mp4").write_bytes(b"not-real-mp4")
        apps = {app.id: app for app in self.engine._effective_window_apps()}
        self.assertIn("local-media:song.mp3", apps)
        self.assertIn("local-media:clip.mp4", apps)
        self.assertEqual(apps["local-media:song.mp3"].kind, "media")
        self.assertEqual(apps["local-media:song.mp3"].media_type, "audio")
        self.assertTrue(apps["local-media:song.mp3"].visualizer)
        self.assertEqual(apps["local-media:clip.mp4"].kind, "media")
        self.assertEqual(apps["local-media:clip.mp4"].media_type, "video")
        self.assertFalse(apps["local-media:clip.mp4"].visualizer)
        self.assertEqual(
            apps["local-media:song.mp3"].source,
            "content/media/song.mp3",
        )
        self.assertTrue(
            apps["local-media:song.mp3"].public(self.config.root)["visualizer"]
        )

    async def test_explicit_media_config_wins_over_auto_discovery(self) -> None:
        self.config.root = Path(self.tempdir.name)
        media_dir = self.config.root / "content" / "media"
        media_dir.mkdir(parents=True)
        (media_dir / "song.mp3").write_bytes(b"not-real-mp3")
        self.config.headwindow.apps.clear()
        self.config.headwindow.apps.append(
            HeadWindowAppConfig(
                id="my-song",
                title="我的歌",
                kind="music",
                source="content/media/song.mp3",
                weight=0,
            )
        )
        apps = {app.id: app for app in self.engine._effective_window_apps()}
        self.assertIn("my-song", apps)
        self.assertNotIn("local-media:song.mp3", apps)
        self.assertEqual(apps["my-song"].weight, 0)

    async def test_debug_event_is_scheduled_and_visible_in_schedule(self) -> None:
        self.config.pet.random_action_enabled = False
        result = self.engine.request_debug_event(kind="browse", delay_sec=5)
        self.assertTrue(result["ok"])
        occurrence = self.db.get_occurrence(result["occurrence"]["id"])
        self.assertEqual(occurrence["origin"], "debug")
        self.assertEqual(occurrence["scheduled_local"], "2026-12-21T15:00:05")

        snapshot = self.engine.schedule_snapshot(
            date(2026, 12, 21), date(2026, 12, 21)
        )
        events = snapshot["days"][0]["events"]
        self.assertTrue(
            any(event["id"] == occurrence["id"] for event in events)
        )
        self.assertTrue(
            any(
                event["id"] == occurrence["id"] and event["origin"] == "debug"
                for event in events
            )
        )

    async def test_request_event_same_key_is_idempotent(self) -> None:
        scheduled = datetime(2026, 12, 21, 15, 0, 5)
        first, created = self.engine.request_event(
            definition_id="system.ambient_action",
            origin="debug",
            scheduled_at=scheduled,
            occurrence_key="request:same-key",
        )
        self.assertTrue(created)
        second, created_again = self.engine.request_event(
            definition_id="system.ambient_action",
            origin="debug",
            scheduled_at=scheduled,
            occurrence_key="request:same-key",
        )
        self.assertFalse(created_again)
        self.assertEqual(second["id"], first["id"])
        self.assertEqual(
            len(
                self.db.occurrences_between(
                    datetime(2026, 12, 21, 15, 0).timestamp(),
                    datetime(2026, 12, 21, 15, 1).timestamp(),
                    limit=100,
                )
            ),
            1,
        )

    async def test_ambient_slot_moves_past_nearby_pending_event(self) -> None:
        candidate = datetime(2026, 12, 21, 15, 10).timestamp()
        self.engine.request_event(
            definition_id="system.ambient_action",
            origin="debug",
            scheduled_at=datetime.fromtimestamp(candidate),
            occurrence_key="request:slot-blocker",
        )
        moved = self.engine._find_ambient_slot(candidate, 10)
        self.assertGreater(moved, candidate)
        self.assertAlmostEqual(moved, candidate + 10, delta=0.001)

    async def test_ambient_events_are_filtered_from_default_snapshot(self) -> None:
        await self.tick(datetime(2026, 12, 21, 15, 0, 6))
        pending = self.pending_ambient()
        self.assertEqual(len(pending), 1)
        hidden = self.engine.schedule_snapshot(
            date(2026, 12, 21), date(2026, 12, 21)
        )
        self.assertFalse(
            any(event["origin"] == "ambient" for event in hidden["days"][0]["events"])
        )
        shown = self.engine.schedule_snapshot(
            date(2026, 12, 21),
            date(2026, 12, 21),
            include_ambient=True,
        )
        self.assertTrue(
            any(event["origin"] == "ambient" for event in shown["days"][0]["events"])
        )

    async def test_pending_ambient_is_recovered_after_restart(self) -> None:
        await self.tick(datetime(2026, 12, 21, 15, 0, 6))
        first = self.pending_ambient()
        self.assertEqual(len(first), 1)
        await self.engine.stop()

        self.engine = self._make_engine()
        await self.engine.start()
        recovered = self.pending_ambient()
        self.assertEqual([item["id"] for item in recovered], [first[0]["id"]])

        # The due event is still pending; the restarted chain must not add another.
        await self.tick(datetime(2026, 12, 21, 15, 0, 6))
        self.assertEqual(len(self.pending_ambient()), 1)



if __name__ == "__main__":
    unittest.main()
