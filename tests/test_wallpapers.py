"""Focused tests for the persistent wallpaper pool and refresh event."""

from __future__ import annotations

import asyncio
import re
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path

import httpx

from backend.config import Config
from backend.db import Database
from backend.memes import MemePool
from backend.schedule import ScheduleEngine
from backend.sentences import SentencePool
from backend.wallpapers import RefreshReport, WallpaperService

ROOT = Path(__file__).resolve().parents[1]


class WallpaperLLM:
    available = True

    def __init__(self) -> None:
        self.calls = 0

    async def generate(self, *args, **kwargs) -> str:
        self.calls += 1
        return (
            "<!doctype html><html><head><style>"
            "html,body{margin:0;height:100%;background:#041321;overflow:hidden}"
            "@keyframes drift{to{transform:translateY(-8px)}}"
            ".orb{position:absolute;inset:20%;border-radius:50%;"
            "background:radial-gradient(circle,#3bb8e8,transparent 65%);"
            "animation:drift 6s ease-in-out infinite alternate}"
            "</style></head><body><div class='orb'></div></body></html>"
        )


class FakeResponse:
    def __init__(
        self,
        *,
        payload: dict | None = None,
        content: bytes = b"",
        headers: dict[str, str] | None = None,
        status: int = 200,
    ) -> None:
        self._payload = payload or {}
        self.content = content
        self.headers = headers or {}
        self.status_code = status

    def json(self) -> dict:
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}",
                request=httpx.Request("GET", "https://example.invalid"),
                response=httpx.Response(self.status_code),
            )


class FakeBing:
    def __init__(self, images: list[dict], *, fail_json: bool = False) -> None:
        self.images = list(images)
        self.fail_json = fail_json
        self.json_calls = 0
        self.image_calls = 0
        self.closed = False

    async def get(self, url: str, **kwargs) -> FakeResponse:
        if "HPImageArchive" in url:
            self.json_calls += 1
            if self.fail_json:
                raise httpx.ConnectTimeout("timed out")
            return FakeResponse(payload={"images": self.images})
        self.image_calls += 1
        return FakeResponse(
            content=b"wallpaper-bytes" * 3000,
            headers={"content-type": "image/jpeg"},
        )

    async def aclose(self) -> None:
        self.closed = True


def bing_images(start: int = 20, count: int = 8) -> list[dict]:
    return [
        {
            "startdate": f"202612{start - index:02d}",
            "enddate": f"202612{start - index + 1:02d}",
            "url": f"/th?id=OHR.Test{index}_1920x1080.jpg",
            "title": f"测试壁纸 {index}",
            "copyright": "test",
        }
        for index in range(count)
    ]


class WallpaperServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.config = Config()
        self.tempdir = tempfile.TemporaryDirectory()
        self.llm = WallpaperLLM()
        self.service = WallpaperService(
            self.config, self.llm, Path(self.tempdir.name)
        )
        await self.service._http.aclose()
        self.fake_http = FakeBing(bing_images())
        self.service._http = self.fake_http

    async def asyncTearDown(self) -> None:
        await self.service.close()
        self.tempdir.cleanup()

    def set_images(self, images: list[dict], *, fail: bool = False) -> None:
        self.fake_http.images = list(images)
        self.fake_http.fail_json = fail

    async def test_initial_pool_fetches_bing_and_generates_dynamic(self) -> None:
        self.assertTrue(self.service.needs_refresh())
        report = await self.service.refresh_async()
        self.assertTrue(report.ok)
        self.assertEqual(report.static_added, 5)
        self.assertEqual(report.dynamic_added, 4)
        self.assertEqual(report.archived, 0)
        self.assertEqual(self.llm.calls, 4)

        snapshot = self.service.snapshot()
        self.assertEqual(snapshot["static_count"], 5)
        self.assertEqual(snapshot["dynamic_count"], 5)
        self.assertEqual(len(snapshot["items"]), 10)
        self.assertEqual(snapshot["current"]["id"], "builtin.ocean")
        self.assertFalse(snapshot["needs_refresh"])

        dynamic = next(
            item
            for item in snapshot["items"]
            if item["kind"] == "dynamic" and item["source"] == "llm"
        )
        html = self.service.read_code(dynamic["id"])
        self.assertIn("Content-Security-Policy", html)
        self.assertNotIn("https://", html.split("<body>")[0])

    async def test_force_static_refresh_keeps_dynamic_and_skips_llm(self) -> None:
        await self.service.refresh_async()
        llm_calls = self.llm.calls
        before = self.service.snapshot()
        before_dynamic = {
            item["id"] for item in before["items"] if item["kind"] == "dynamic"
        }

        self.set_images(bing_images(start=25, count=8))
        report = await self.service.refresh_static()
        self.assertTrue(report.ok)
        self.assertEqual(report.static_added, 5)
        self.assertEqual(report.archived, 5)
        self.assertEqual(self.llm.calls, llm_calls)

        after = self.service.snapshot()
        self.assertEqual(after["static_count"], 5)
        self.assertEqual(after["dynamic_count"], 5)
        self.assertEqual(
            {item["id"] for item in after["items"] if item["kind"] == "dynamic"},
            before_dynamic,
        )
        self.assertEqual(after["current"]["id"], "builtin.ocean")
        self.assertEqual(len(self.service._pool["archive"]), 5)

    async def test_expired_items_are_archived_with_ascii_filenames(self) -> None:
        await self.service.refresh_async()
        now = time.time()
        for item in self.service._pool["items"]:
            if item.get("source") != "builtin":
                item["created_at"] = now - 12 * 86400
        self.set_images(bing_images(start=28, count=8))
        report = await self.service.refresh_async()
        self.assertTrue(report.ok)
        self.assertEqual(report.archived, 9)
        snapshot = self.service.snapshot()
        self.assertEqual(snapshot["static_count"], 5)
        self.assertEqual(snapshot["dynamic_count"], 5)
        self.assertFalse(snapshot["needs_refresh"])

        archive = self.service._pool["archive"]
        self.assertEqual(len(archive), 9)
        for entry in archive:
            self.assertRegex(entry["archive_file"], r"^[A-Za-z0-9._-]+$")
            self.assertTrue((self.service.archive_dir / entry["archive_file"]).is_file())

    async def test_bing_timeout_falls_back_to_llm_dynamic_scenes(self) -> None:
        self.set_images([], fail=True)
        report = await self.service.refresh_async()
        self.assertTrue(report.ok)
        self.assertEqual(report.static_added, 0)
        self.assertEqual(report.dynamic_added, 9)
        self.assertEqual(self.llm.calls, 9)
        snapshot = self.service.snapshot()
        self.assertEqual(snapshot["static_count"], 0)
        self.assertEqual(snapshot["dynamic_count"], 10)
        self.assertIn("bing error", report.detail)

    async def test_draw_never_selects_current_item(self) -> None:
        await self.service.refresh_async()
        snapshot = await self.service.draw()
        self.assertIsNotNone(snapshot["selected"])
        self.assertNotEqual(snapshot["selected"]["id"], "builtin.ocean")
        self.assertEqual(snapshot["current"]["id"], snapshot["selected"]["id"])

    async def test_draw_is_idempotent_for_the_same_occurrence_key(self) -> None:
        await self.service.refresh_async()
        first = await self.service.draw(draw_key="ambient:test-key")
        self.assertFalse(first["draw_replayed"])
        self.assertIsNotNone(first["selected"])

        second = await self.service.draw(draw_key="ambient:test-key")
        self.assertTrue(second["draw_replayed"])
        self.assertEqual(second["selected"]["id"], first["selected"]["id"])
        self.assertEqual(second["current"]["id"], first["current"]["id"])
        self.assertEqual(
            [item["id"] for item in second["items"]],
            [item["id"] for item in first["items"]],
        )

    async def test_different_draw_keys_can_select_different_items(self) -> None:
        await self.service.refresh_async()
        first = await self.service.draw(draw_key="event:one")
        second = await self.service.draw(draw_key="event:two")
        self.assertFalse(second["draw_replayed"])
        self.assertNotEqual(first["selected"]["id"], second["selected"]["id"])


class FakeWallpaperService:
    def __init__(self) -> None:
        self.calls = 0

    async def refresh_async(self) -> RefreshReport:
        self.calls += 1
        return RefreshReport(ok=True, dynamic_added=1, detail="fake refresh")

    def snapshot(self) -> dict:
        return {"current": {"id": "builtin.ocean"}}


class WallpaperEventTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.config = Config()
        self.config.night.enabled = True
        self.tempdir = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tempdir.name) / "pet.db")
        self.memes = MemePool(ROOT / "assets" / "memes", self.config.memes)
        self.sentences = SentencePool.load(ROOT / "content" / "sentences.json")
        self.clock = [datetime(2026, 12, 22, 0, 0)]
        self.active = False
        self.fake_wallpaper = FakeWallpaperService()
        self.engine = ScheduleEngine(
            self.config,
            self.db,
            self.memes,
            self.sentences,
            WallpaperLLM(),
            has_active_client=lambda: self.active,
            on_message=lambda message: None,
            on_animation=lambda *args: None,
            now_func=lambda: self.clock[0],
            wallpaper=self.fake_wallpaper,
        )
        await self.engine.start()

    async def asyncTearDown(self) -> None:
        await self.engine.stop()
        self.db.close()
        self.tempdir.cleanup()

    async def test_refresh_request_deduplicates_and_runs_without_client(self) -> None:
        first = self.engine.request_wallpaper_refresh(reason="test")
        self.assertIsNotNone(first)
        second = self.engine.request_wallpaper_refresh(reason="test again")
        self.assertEqual(first["id"], second["id"])
        pending = self.db.pending_occurrences(definition_id="system.wallpaper_refresh")
        self.assertEqual(len(pending), 1)

        self.clock[0] = datetime(2026, 12, 22, 0, 6)
        await self.engine.tick(self.clock[0])
        await asyncio.sleep(0.05)

        self.assertEqual(self.fake_wallpaper.calls, 1)
        done = self.db.get_occurrence(first["id"])
        self.assertIsNotNone(done)
        self.assertEqual(done["status"], "done")

    async def test_refresh_request_can_be_retried_after_failure(self) -> None:
        first = self.engine.request_wallpaper_refresh(reason="test")
        self.clock[0] = datetime(2026, 12, 22, 0, 6)
        await self.engine.tick(self.clock[0])
        await asyncio.sleep(0.05)
        done = self.db.get_occurrence(first["id"])
        self.assertEqual(done["status"], "done")

        later = self.engine.request_wallpaper_refresh(reason="next round")
        self.assertIsNotNone(later)
        self.assertNotEqual(first["id"], later["id"])
        pending = self.db.pending_occurrences(definition_id="system.wallpaper_refresh")
        self.assertEqual(len(pending), 1)


if __name__ == "__main__":
    unittest.main()
