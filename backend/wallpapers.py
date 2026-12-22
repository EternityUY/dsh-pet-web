"""Persistent wallpaper pool with Bing images and LLM-generated dynamic scenes.

The pool aims for a configurable mix of still Bing wallpapers and code-drawn
animated scenes.  Expired entries are moved to ``data/wallpapers/archive`` with
ASCII-only file names instead of being deleted.  The built-in ocean scene is
always available as a permanent fallback and counts as one dynamic wallpaper.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import re
import shutil
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from .config import Config
from .llm import LLMClient

log = logging.getLogger("petweb.wallpapers")

BUILTIN_OCEAN_ID = "builtin.ocean"
BING_ENDPOINT = "https://www.bing.com/HPImageArchive.aspx"
BING_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

DYNAMIC_THEMES = [
    ("深海气泡", "深蓝色海底、缓慢上浮的气泡、柔和光束"),
    ("极光夜空", "寒冷的极光夜空、缓慢流动的绿色与紫色光带"),
    ("雨夜窗景", "雨夜窗外的模糊灯光、玻璃上的水痕"),
    ("萤火森林", "夜晚的森林、缓慢漂浮的萤火"),
    ("云海日出", "高空的云海、缓慢移动的晨光"),
    ("雪原星空", "安静的雪原、缓慢旋转的星空"),
    ("荷塘月色", "月夜荷塘、轻轻晃动的水面与荷叶"),
    ("霓虹雨巷", "雨后的霓虹街巷、地面倒影"),
]

DYNAMIC_SYSTEM = """你是前端视觉工程师。只输出一份完整、可直接运行的 HTML 文档，不要解释，不要 Markdown 代码围栏。
硬性要求：
- 所有 CSS 和 JS 内联，文档自包含；不加载任何外部字体、图片、接口或脚本。
- 不使用 fetch、XMLHttpRequest、WebSocket，不访问 window.parent / window.top。
- 不使用 localStorage / sessionStorage / indexedDB，不读写 cookie，不跳转页面。
- 不显示文字、按钮、控件、水印或菜单。
- 画面铺满整个视口，html/body 边距为 0，overflow hidden。
- 动画缓慢、循环、柔和，适合作为桌宠的背景；避免高亮闪烁和快速运动。
- 不依赖用户交互；用 CSS 动画或 requestAnimationFrame。
- 背景偏暗，控制粒子/元素数量，照顾低性能设备。"""

CSP_META = (
    '<meta http-equiv="Content-Security-Policy" content="'
    "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
    "img-src data: blob:; font-src data:; media-src data: blob:; "
    "connect-src 'none'; frame-src 'none'; object-src 'none'; base-uri 'none'; "
    'form-action \'none\'">'
)
BASE_STYLE = (
    "<style>html,body{margin:0;width:100%;height:100%;overflow:hidden;"
    "background:#041321;}</style>"
)


class WallpaperError(Exception):
    """A readable wallpaper-pool failure."""


@dataclass
class RefreshReport:
    ok: bool
    static_added: int = 0
    dynamic_added: int = 0
    archived: int = 0
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "static_added": self.static_added,
            "dynamic_added": self.dynamic_added,
            "archived": self.archived,
            "detail": self.detail,
        }


class WallpaperService:
    def __init__(self, config: Config, llm: LLMClient, root: Path) -> None:
        self.config = config
        self.llm = llm
        self.root = root / "data" / "wallpapers"
        self.active_dir = self.root / "active"
        self.static_dir = self.active_dir / "static"
        self.dynamic_dir = self.active_dir / "dynamic"
        self.archive_dir = self.root / "archive"
        self.pool_path = self.root / "pool.json"
        for directory in (
            self.root,
            self.active_dir,
            self.static_dir,
            self.dynamic_dir,
            self.archive_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
        self._lock = asyncio.Lock()
        self._refresh_lock = asyncio.Lock()
        self._dynamic_sem = asyncio.Semaphore(
            max(1, int(config.wallpaper.llm_max_concurrent))
        )
        self._http = httpx.AsyncClient(
            timeout=httpx.Timeout(config.wallpaper.bing_timeout_sec, connect=5.0),
            limits=httpx.Limits(max_connections=6, max_keepalive_connections=3),
        )
        self._pool = self._load_pool()

    # ------------------------------------------------------------------
    # lifecycle and files
    # ------------------------------------------------------------------
    async def close(self) -> None:
        await self._http.aclose()

    def _builtin_item(self) -> dict[str, Any]:
        return {
            "id": BUILTIN_OCEAN_ID,
            "kind": "dynamic",
            "source": "builtin",
            "title": "深海气泡",
            "created_at": time.time(),
            "last_used_at": None,
            "permanent": True,
            "builtin": "ocean",
        }

    def _new_pool(self) -> dict[str, Any]:
        return {
            "version": 1,
            "current_id": BUILTIN_OCEAN_ID,
            "updated_at": time.time(),
            "items": [self._builtin_item()],
            "archive": [],
            "draws": {},
        }

    def _load_pool(self) -> dict[str, Any]:
        if not self.pool_path.exists():
            pool = self._new_pool()
            self._write_pool(pool)
            return pool
        try:
            data = json.loads(self.pool_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            log.exception("failed to read wallpaper pool; starting from builtin fallback")
            pool = self._new_pool()
            self._write_pool(pool)
            return pool
        if not isinstance(data, dict):
            return self._new_pool()
        items = data.get("items")
        if not isinstance(items, list):
            items = []
        items = [item for item in items if isinstance(item, dict) and item.get("id")]
        if not any(item.get("id") == BUILTIN_OCEAN_ID for item in items):
            items.insert(0, self._builtin_item())
        archive = data.get("archive")
        if not isinstance(archive, list):
            archive = []
        draws = data.get("draws")
        if not isinstance(draws, dict):
            draws = {}
        current_id = str(data.get("current_id") or BUILTIN_OCEAN_ID)
        if current_id not in {item["id"] for item in items}:
            current_id = BUILTIN_OCEAN_ID
        pool = {
            "version": int(data.get("version") or 1),
            "current_id": current_id,
            "updated_at": float(data.get("updated_at") or time.time()),
            "items": items,
            "archive": archive,
            "draws": draws,
        }
        return pool

    def _write_pool(self, pool: dict[str, Any] | None = None) -> None:
        target = pool if pool is not None else self._pool
        target["updated_at"] = time.time()
        temp = self.pool_path.with_suffix(".json.tmp")
        temp.write_text(
            json.dumps(target, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temp.replace(self.pool_path)

    def _save_pool_locked(self) -> None:
        self._write_pool(self._pool)

    def _safe_name(self, value: str) -> str:
        cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", str(value)).strip("-._")
        return cleaned or "wallpaper"

    def _item_by_id(self, wallpaper_id: str) -> dict[str, Any] | None:
        for item in self._pool.get("items", []):
            if item.get("id") == wallpaper_id:
                return item
        return None

    def _public_item(self, item: dict[str, Any], now: float) -> dict[str, Any]:
        kind = str(item.get("kind") or "")
        source = str(item.get("source") or "")
        builtin = source == "builtin"
        expired = self._expired(item, now)
        image_url = None
        code_url = None
        if kind == "static":
            image_url = f"/api/wallpapers/{quote(str(item['id']), safe='')}/image"
        elif kind == "dynamic" and not builtin:
            code_url = f"/api/wallpapers/{quote(str(item['id']), safe='')}/code"
        return {
            "id": item.get("id"),
            "kind": kind,
            "source": source,
            "title": item.get("title") or ("深海气泡" if builtin else "壁纸"),
            "created_at": item.get("created_at"),
            "last_used_at": item.get("last_used_at"),
            "permanent": bool(item.get("permanent")),
            "builtin": item.get("builtin"),
            "preview": "ocean" if builtin else kind,
            "expired": expired,
            "age_sec": max(0.0, now - float(item.get("created_at") or now)),
            "image_url": image_url,
            "code_url": code_url,
        }

    def snapshot(self) -> dict[str, Any]:
        now = time.time()
        items = [self._public_item(item, now) for item in self._pool["items"]]
        current = next(
            (item for item in items if item["id"] == self._pool.get("current_id")),
            items[0] if items else None,
        )
        return {
            "enabled": bool(self.config.wallpaper.enabled),
            "current": current,
            "items": items,
            "static_count": sum(1 for item in items if item["kind"] == "static"),
            "dynamic_count": sum(1 for item in items if item["kind"] == "dynamic"),
            "targets": {
                "static": int(self.config.wallpaper.static_count),
                "dynamic": int(self.config.wallpaper.dynamic_count),
                "total": int(self.config.wallpaper.pool_size),
            },
            "needs_refresh": self.needs_refresh(now),
            "refresh_delay_sec": int(self.config.wallpaper.refresh_delay_sec),
        }

    # ------------------------------------------------------------------
    # age / targets
    # ------------------------------------------------------------------
    def _expired(self, item: dict[str, Any], now: float) -> bool:
        if item.get("permanent") or item.get("source") == "builtin":
            return False
        days = (
            self.config.wallpaper.static_max_age_days
            if item.get("kind") == "static"
            else self.config.wallpaper.dynamic_max_age_days
        )
        created = float(item.get("created_at") or now)
        return now - created > days * 86400

    def _counts(self, items: list[dict[str, Any]]) -> tuple[int, int]:
        static = sum(1 for item in items if item.get("kind") == "static")
        dynamic = sum(1 for item in items if item.get("kind") == "dynamic")
        return static, dynamic

    def _expired_non_current(self, now: float) -> list[dict[str, Any]]:
        current_id = self._pool.get("current_id")
        return [
            item
            for item in self._pool.get("items", [])
            if item.get("id") != current_id and self._expired(item, now)
        ]

    def needs_refresh(self, now: float | None = None) -> bool:
        if not self.config.wallpaper.enabled:
            return False
        now = time.time() if now is None else now
        expired = self._expired_non_current(now)
        static, dynamic = self._counts(self._pool.get("items", []))
        static_need = max(0, int(self.config.wallpaper.static_count) - static)
        dynamic_need = max(0, int(self.config.wallpaper.dynamic_count) - dynamic)
        if not getattr(self.llm, "available", False):
            dynamic_need = 0
        return bool(expired or static_need > 0 or dynamic_need > 0)

    # ------------------------------------------------------------------
    # static fallback
    # ------------------------------------------------------------------
    def image_path(self, wallpaper_id: str) -> Path:
        item = self._item_by_id(wallpaper_id)
        if item is None or item.get("kind") != "static":
            raise WallpaperError("找不到这张静态壁纸")
        relative = str(item.get("file") or "")
        path = (self.active_dir / relative).resolve()
        try:
            path.relative_to(self.active_dir.resolve())
        except ValueError as exc:
            raise WallpaperError("壁纸路径不合法") from exc
        if not path.is_file():
            raise WallpaperError("壁纸文件不存在")
        return path

    def read_code(self, wallpaper_id: str) -> str:
        item = self._item_by_id(wallpaper_id)
        if item is None or item.get("kind") != "dynamic" or item.get("source") == "builtin":
            raise WallpaperError("找不到这张动态壁纸")
        relative = str(item.get("file") or "")
        path = (self.active_dir / relative).resolve()
        try:
            path.relative_to(self.active_dir.resolve())
        except ValueError as exc:
            raise WallpaperError("壁纸路径不合法") from exc
        try:
            return path.read_text(encoding="utf-8")
        except OSError as exc:
            raise WallpaperError("动态壁纸文件不存在") from exc

    # ------------------------------------------------------------------
    # download / generation
    # ------------------------------------------------------------------
    async def _fetch_bing(
        self,
        count: int,
        *,
        exclude_dates: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        if count <= 0:
            return []

        async def fetch_page(index: int) -> list[dict[str, Any]]:
            response = await self._http.get(
                BING_ENDPOINT,
                params={"format": "js", "idx": index, "n": 8, "mkt": "zh-CN"},
                headers={"User-Agent": BING_USER_AGENT},
            )
            response.raise_for_status()
            data = response.json()
            images = data.get("images")
            if not isinstance(images, list):
                return []
            return [entry for entry in images if isinstance(entry, dict)]

        # The unofficial archive endpoint returns today's window for idx=0 and
        # an older window for idx=8.  Pulling both gives us enough genuinely
        # new images for repeated debug refreshes and for the 5-static target.
        page_results = await asyncio.gather(
            fetch_page(0), fetch_page(8), return_exceptions=True
        )
        images: list[dict[str, Any]] = []
        seen_dates: set[str] = set()
        errors: list[Exception] = []
        for result in page_results:
            if isinstance(result, Exception):
                errors.append(result)
                log.warning("bing wallpaper page failed: %s", result)
                continue
            for entry in result:
                startdate = str(entry.get("startdate") or "").strip()
                if not startdate or startdate in seen_dates:
                    continue
                seen_dates.add(startdate)
                images.append(entry)
        if not images:
            detail = str(errors[0]) if errors else "没有返回图片"
            raise WallpaperError(f"必应壁纸接口失败：{detail}")
        candidates: list[dict[str, Any]] = []
        for entry in images:
            startdate = str(entry.get("startdate") or "").strip()
            if exclude_dates and startdate in exclude_dates:
                continue
            candidates.append(entry)
        candidates = candidates[:count]
        if not candidates:
            return []

        async def download(entry: dict[str, Any]) -> dict[str, Any] | None:
            url = str(entry.get("url") or "")
            if url.startswith("/"):
                url = "https://www.bing.com" + url
            if not url.startswith("https://"):
                return None
            startdate = str(entry.get("startdate") or "unknown")
            digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:8]
            item_id = f"static.bing.{startdate}.{digest}"
            if self._item_by_id(item_id) is not None:
                return None
            try:
                image_response = await self._http.get(
                    url, headers={"User-Agent": BING_USER_AGENT}
                )
                image_response.raise_for_status()
                content = image_response.content
                content_type = (image_response.headers.get("content-type") or "").lower()
                if len(content) < 20000 or not content_type.startswith("image/"):
                    log.warning("bing image rejected: %s (%s bytes)", url, len(content))
                    return None
            except httpx.HTTPError as exc:
                log.warning("bing image download failed: %s", exc)
                return None
            filename = f"{item_id}.jpg"
            target = self.static_dir / filename
            target.write_bytes(content)
            return {
                "id": item_id,
                "kind": "static",
                "source": "bing",
                "title": str(entry.get("title") or "必应壁纸"),
                "copyright": str(entry.get("copyright") or ""),
                "bing_date": startdate,
                "created_at": time.time(),
                "last_used_at": None,
                "file": f"static/{filename}",
                "source_url": url,
            }

        results = await asyncio.gather(
            *(download(entry) for entry in candidates), return_exceptions=True
        )
        items: list[dict[str, Any]] = []
        for result in results:
            if isinstance(result, dict):
                items.append(result)
            elif isinstance(result, Exception):
                log.warning("bing wallpaper task failed: %s", result)
        return items

    def _clean_generated_html(self, raw: str) -> str | None:
        text = (raw or "").strip()
        fenced = re.search(r"```(?:html)?\s*(.*?)```", text, re.IGNORECASE | re.DOTALL)
        if fenced:
            text = fenced.group(1).strip()
        if not text or len(text) > 220000:
            return None
        lower = text.lower()
        if "<html" not in lower and "<!doctype" not in lower:
            return None
        banned = [
            r"<script[^>]+\bsrc\s*=",
            r"<link[^>]+\bhref\s*=",
            r"@import\b",
            r"url\(\s*['\"]?(?:https?:)?//",
            r"\bfetch\s*\(",
            r"\bXMLHttpRequest\b",
            r"\bWebSocket\b",
            r"\bwindow\.parent\b",
            r"\bwindow\.top\b",
            r"\bparent\.",
            r"\btop\.",
            r"\blocalStorage\b",
            r"\bsessionStorage\b",
            r"\bindexedDB\b",
            r"\bdocument\.cookie\b",
            r"\bwindow\.location\b",
            r"\blocation\.href\b",
            r"\bwindow\.open\b",
        ]
        for pattern in banned:
            if re.search(pattern, text, re.IGNORECASE):
                return None
        head = re.search(r"<head[^>]*>", text, re.IGNORECASE)
        injected = CSP_META + BASE_STYLE
        if head:
            start = head.end()
            text = text[:start] + injected + text[start:]
        elif re.search(r"<html[^>]*>", text, re.IGNORECASE):
            text = re.sub(
                r"(<html[^>]*>)",
                r"\1<head>" + injected + "</head>",
                text,
                count=1,
                flags=re.IGNORECASE,
            )
        else:
            text = (
                "<!doctype html><html><head>"
                + injected
                + "</head><body>"
                + text
                + "</body></html>"
            )
        return text

    async def _generate_dynamic_one(self) -> dict[str, Any] | None:
        if not getattr(self.llm, "available", False):
            return None
        theme, description = random.choice(DYNAMIC_THEMES)
        prompt = (
            "请生成一张全屏动态壁纸。\n"
            f"主题：{theme}。画面元素：{description}。\n"
            "风格接近安静的深海动态背景：深色、柔和渐变、慢速动画。\n"
            "只输出完整 HTML，不要解释。"
        )
        for attempt in range(2):
            try:
                async with self._dynamic_sem:
                    raw = await self.llm.generate(
                        DYNAMIC_SYSTEM, [{"role": "user", "content": prompt}]
                    )
            except Exception as exc:
                log.warning("dynamic wallpaper LLM call failed: %s", exc)
                return None
            html = self._clean_generated_html(raw)
            if html:
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                nonce = hashlib.sha1(
                    f"{stamp}-{time.time_ns()}-{theme}".encode("utf-8")
                ).hexdigest()[:8]
                item_id = f"dynamic.llm.{stamp}.{nonce}"
                filename = f"{item_id}.html"
                target = self.dynamic_dir / filename
                target.write_text(html, encoding="utf-8")
                return {
                    "id": item_id,
                    "kind": "dynamic",
                    "source": "llm",
                    "title": f"AI 动态 · {theme}",
                    "theme": theme,
                    "created_at": time.time(),
                    "last_used_at": None,
                    "file": f"dynamic/{filename}",
                }
            log.warning(
                "dynamic wallpaper rejected by validation (attempt %s)",
                attempt + 1,
            )
        return None

    async def _generate_dynamic_batch(self, count: int) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for _ in range(max(0, count)):
            item = await self._generate_dynamic_one()
            if item is not None:
                items.append(item)
        return items

    # ------------------------------------------------------------------
    # archive
    # ------------------------------------------------------------------
    def _archive_name(self, item: dict[str, Any], now: float) -> str:
        source = self._safe_name(str(item.get("source") or "unknown"))
        kind = self._safe_name(str(item.get("kind") or "wallpaper"))
        stem = self._safe_name(str(item.get("id") or "item"))
        suffix = Path(str(item.get("file") or "")).suffix or ".bin"
        stamp = datetime.fromtimestamp(now).strftime("%Y%m%d-%H%M%S")
        return f"{kind}-{source}-{stem}-{stamp}{suffix}"

    def _archive_item_locked(self, item: dict[str, Any], now: float) -> bool:
        if item.get("permanent") or item.get("source") == "builtin":
            return False
        relative = str(item.get("file") or "")
        source = (self.active_dir / relative).resolve() if relative else None
        archive_name = self._archive_name(item, now)
        archive_path = self.archive_dir / archive_name
        if archive_path.exists():
            archive_path = self.archive_dir / (
                f"{archive_path.stem}-{int(now * 1000) % 100000}{archive_path.suffix}"
            )
        moved = False
        if source is not None and source.is_file():
            try:
                shutil.move(str(source), str(archive_path))
                moved = True
            except OSError:
                log.exception("failed to archive wallpaper file %s", source)
                try:
                    shutil.copy2(str(source), str(archive_path))
                    source.unlink()
                    moved = True
                except OSError:
                    log.exception("failed to copy archive %s", source)
        entry = {
            key: item.get(key)
            for key in (
                "id",
                "kind",
                "source",
                "title",
                "theme",
                "copyright",
                "bing_date",
                "created_at",
                "last_used_at",
                "source_url",
            )
            if item.get(key) is not None
        }
        entry["archived_at"] = now
        entry["archive_file"] = archive_name
        if not moved:
            entry["archive_missing"] = True
        self._pool.setdefault("archive", []).append(entry)
        items = self._pool.get("items", [])
        self._pool["items"] = [entry_item for entry_item in items if entry_item.get("id") != item.get("id")]
        if self._pool.get("current_id") == item.get("id"):
            self._pool["current_id"] = BUILTIN_OCEAN_ID
        return True

    def _remove_expired_locked(
        self, expired: list[dict[str, Any]], limit: int, now: float
    ) -> int:
        removed = 0
        for item in expired:
            if removed >= limit:
                break
            if self._item_by_id(str(item.get("id"))) is None:
                continue
            if self._archive_item_locked(item, now):
                removed += 1
        return removed

    # ------------------------------------------------------------------
    # public operations
    # ------------------------------------------------------------------
    async def draw(self, *, draw_key: str | None = None) -> dict[str, Any]:
        async with self._lock:
            now = time.time()
            key = str(draw_key) if draw_key else None
            draws = self._pool.setdefault("draws", {})
            if not isinstance(draws, dict):
                draws = {}
                self._pool["draws"] = draws
            if key and isinstance(draws.get(key), dict):
                entry = draws[key]
                selected_id = str(entry.get("selected_id") or "")
                selected_item = self._item_by_id(selected_id)
                if selected_item is not None:
                    # Replay the saved result instead of drawing a second time.
                    # This is the crash/retry path for wallpaper.draw events.
                    if self._pool.get("current_id") != selected_id:
                        self._pool["current_id"] = selected_id
                        self._save_pool_locked()
                    result = self.snapshot()
                    result["selected"] = next(
                        (
                            item
                            for item in result["items"]
                            if item["id"] == selected_id
                        ),
                        None,
                    )
                    result["draw_replayed"] = True
                    return result
                saved = entry.get("selected")
                if isinstance(saved, dict):
                    result = self.snapshot()
                    result["selected"] = saved
                    result["draw_replayed"] = True
                    return result
            items = self._pool.get("items", [])
            if not items:
                self._pool["items"] = [self._builtin_item()]
                self._pool["current_id"] = BUILTIN_OCEAN_ID
                items = self._pool["items"]
            current_id = self._pool.get("current_id")
            candidates = [item for item in items if item.get("id") != current_id]
            if not candidates:
                candidates = items
            selected = random.choice(candidates)
            old_current = next(
                (item for item in items if item.get("id") == current_id), None
            )
            self._pool["current_id"] = selected["id"]
            selected["last_used_at"] = now
            if (
                old_current is not None
                and old_current.get("id") != selected["id"]
                and self._expired(old_current, now)
            ):
                self._archive_item_locked(old_current, now)
            selected_public = self._public_item(selected, now)
            if key:
                draws[key] = {
                    "selected_id": selected["id"],
                    "selected": selected_public,
                    "created_at": now,
                }
                # Keep the replay ledger bounded; old entries are only useful
                # for a crash/retry soon after the original event.
                if len(draws) > 200:
                    ordered = sorted(
                        draws.items(),
                        key=lambda pair: float(
                            (pair[1] or {}).get("created_at") or 0
                        ),
                    )
                    for old_key, _ in ordered[: len(draws) - 200]:
                        draws.pop(old_key, None)
            self._save_pool_locked()
            result = self.snapshot()
            result["selected"] = next(
                (
                    item
                    for item in result["items"]
                    if item["id"] == selected["id"]
                ),
                selected_public,
            )
            result["draw_replayed"] = False
            return result

    async def refresh_static(self) -> RefreshReport:
        """Synchronously replace static wallpapers (debug checkbox path).

        This deliberately never calls the LLM.  If Bing fails, the old static
        wallpapers stay in place and the caller decides whether to still draw.
        """

        async with self._refresh_lock:
            async with self._lock:
                now = time.time()
                active_static = [
                    item
                    for item in self._pool.get("items", [])
                    if item.get("kind") == "static"
                ]
                needed = max(1, int(self.config.wallpaper.static_count))
                exclude_dates = {
                    str(item.get("bing_date"))
                    for item in active_static
                    if item.get("bing_date")
                }
            try:
                new_items = await self._fetch_bing(needed, exclude_dates=exclude_dates)
            except WallpaperError:
                raise
            if len(new_items) < needed:
                # Bing may only have a few truly new days; allow older candidates
                # rather than refusing to update at all.
                already = {str(item.get("bing_date")) for item in new_items}
                try:
                    extra = await self._fetch_bing(
                        needed - len(new_items),
                        exclude_dates=exclude_dates | already,
                    )
                except WallpaperError:
                    extra = []
                new_items.extend(extra)
            if not new_items:
                raise WallpaperError("必应壁纸更新失败，保留旧静态壁纸")
            async with self._lock:
                now = time.time()
                old_static = [
                    item
                    for item in self._pool.get("items", [])
                    if item.get("kind") == "static"
                ]
                limit = min(len(old_static), len(new_items))
                removed = self._remove_expired_locked(old_static, limit, now)
                current_id = self._pool.get("current_id")
                if any(item.get("id") == current_id for item in old_static[:removed]):
                    self._pool["current_id"] = BUILTIN_OCEAN_ID
                for item in new_items:
                    if self._item_by_id(item["id"]) is None:
                        self._pool["items"].append(item)
                self._save_pool_locked()
                return RefreshReport(
                    ok=True,
                    static_added=len(new_items),
                    archived=removed,
                    detail=f"static refreshed: +{len(new_items)}",
                )

    async def refresh_async(self) -> RefreshReport:
        """Asynchronous event path: replace expired/missing wallpapers.

        Bing is tried first for static slots; when it fails or returns too few,
        the LLM is asked to draw dynamic wallpapers for the missing slots.  The
        currently displayed wallpaper is never archived by this background
        pass, so an open page is not changed from under the user.
        """

        async with self._refresh_lock:
            async with self._lock:
                now = time.time()
                expired = self._expired_non_current(now)
                current_id = self._pool.get("current_id")
                keep = [
                    item
                    for item in self._pool.get("items", [])
                    if item.get("id") == current_id
                    or not self._expired(item, now)
                ]
                static_keep, dynamic_keep = self._counts(keep)
                static_need = max(
                    0, int(self.config.wallpaper.static_count) - static_keep
                )
                dynamic_need = max(
                    0, int(self.config.wallpaper.dynamic_count) - dynamic_keep
                )
                active_dates = {
                    str(item.get("bing_date"))
                    for item in self._pool.get("items", [])
                    if item.get("bing_date")
                }
                archive_dates = {
                    str(item.get("bing_date"))
                    for item in self._pool.get("archive", [])
                    if item.get("bing_date")
                }
            new_static: list[dict[str, Any]] = []
            bing_error = ""
            if static_need:
                try:
                    new_static = await self._fetch_bing(
                        static_need,
                        exclude_dates=active_dates | archive_dates,
                    )
                except WallpaperError as exc:
                    bing_error = str(exc)
                    log.warning("wallpaper refresh: %s", exc)
            static_shortfall = max(0, static_need - len(new_static))
            if static_shortfall and not getattr(self.llm, "available", False):
                log.warning(
                    "wallpaper refresh: static shortfall=%s and LLM unavailable",
                    static_shortfall,
                )
            dynamic_request = dynamic_need + static_shortfall
            new_dynamic = await self._generate_dynamic_batch(dynamic_request)
            async with self._lock:
                now = time.time()
                expired_now = self._expired_non_current(now)
                combined_new = new_static + new_dynamic
                for item in combined_new:
                    if self._item_by_id(item["id"]) is None:
                        self._pool["items"].append(item)
                removed = self._remove_expired_locked(
                    expired_now, len(combined_new), now
                )
                self._save_pool_locked()
                detail_bits = [
                    f"static +{len(new_static)}",
                    f"dynamic +{len(new_dynamic)}",
                    f"archived {removed}",
                ]
                if bing_error:
                    detail_bits.append(f"bing error: {bing_error}")
                if static_shortfall:
                    detail_bits.append(f"static shortfall {static_shortfall}")
                return RefreshReport(
                    ok=bool(combined_new or removed),
                    static_added=len(new_static),
                    dynamic_added=len(new_dynamic),
                    archived=removed,
                    detail=", ".join(detail_bits),
                )
