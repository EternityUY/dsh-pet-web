"""Focused regression tests for the deterministic schedule and night chain."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

from backend.config import Config, night_window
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


if __name__ == "__main__":
    unittest.main()
