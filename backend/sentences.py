"""Fixed sentence pools for goodnight/goodmorning greetings and night disturbances.

Candidates live in ``content/sentences.json`` so they can be reviewed and
versioned without touching SQLite.  Send records and usage counters are kept in
SQLite; the JSON file is the reviewed content, not mutable runtime state.
"""

from __future__ import annotations

import json
import logging
import random
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Sequence

log = logging.getLogger("petweb.sentences")

SLOT_GOODNIGHT = "goodnight"
SLOT_GOODMORNING = "goodmorning"
SLOT_DISTURB = "disturb"

TRIGGERS = ("click", "drag", "chat", "voice", "whisper", "action")


def time_band_of(value: datetime) -> str:
    """Map a local time to the plan's five bands (plus ``any`` for pools)."""

    hour = value.hour
    if hour < 5:
        return "late_night"
    if hour < 12:
        return "morning"
    if hour < 14:
        return "noon"
    if hour < 18:
        return "afternoon"
    return "evening"


@dataclass(frozen=True)
class GreetingLine:
    id: str
    text: str
    slot: str
    weekdays: tuple[int, ...] = ()
    time_band: str = "any"
    meme_names: tuple[str, ...] = ()
    weight: float = 1.0
    enabled: bool = True

    def matches(self, slot: str, planned: datetime) -> bool:
        if not self.enabled or self.slot != slot or not self.text.strip():
            return False
        if self.weekdays and planned.isoweekday() not in self.weekdays:
            return False
        band = time_band_of(planned)
        return self.time_band in ("any", band)


@dataclass(frozen=True)
class DisturbLine:
    id: str
    text: str
    triggers: tuple[str, ...] = ()
    meme_names: tuple[str, ...] = ()
    weight: float = 1.0
    enabled: bool = True

    def matches(self, trigger: str) -> bool:
        return bool(
            self.enabled
            and self.text.strip()
            and (trigger in self.triggers or not self.triggers)
        )


@dataclass
class SentencePool:
    path: Path
    greetings: tuple[GreetingLine, ...] = ()
    disturbs: tuple[DisturbLine, ...] = ()
    fallbacks: dict[str, str] = field(default_factory=dict)
    safety_keywords: tuple[str, ...] = ()
    safe_replies: tuple[str, ...] = ()
    rng: random.Random = field(default_factory=random.Random)

    # ----- loading -------------------------------------------------------
    @classmethod
    def load(cls, path: Path, *, rng: random.Random | None = None) -> "SentencePool":
        if not path.is_file():
            log.warning("固定句池文件不存在：%s", path)
            return cls(path=path, rng=rng or random.Random())
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("固定句池读取失败（%s）：%s", exc, path)
            raw = {}
        if not isinstance(raw, dict):
            log.warning("固定句池不是 JSON 对象：%s", path)
            raw = {}

        greetings: list[GreetingLine] = []
        seen_greeting_ids: set[str] = set()
        for item in raw.get("greetings") or []:
            if not isinstance(item, dict):
                continue
            line_id = str(item.get("id") or "").strip()
            text = str(item.get("text") or "").strip()
            slot = str(item.get("slot") or "").strip()
            if not line_id or not text or slot not in (SLOT_GOODNIGHT, SLOT_GOODMORNING):
                log.warning("跳过无效问候句：%s", item)
                continue
            if line_id in seen_greeting_ids:
                log.warning("跳过重复问候句 ID：%s", line_id)
                continue
            weekdays = tuple(
                sorted(
                    {
                        int(day)
                        for day in (item.get("weekdays") or [])
                        if isinstance(day, (int, float))
                        and 1 <= int(day) <= 7
                    }
                )
            )
            band = str(item.get("time_band") or "any")
            if band not in (
                "any",
                "late_night",
                "morning",
                "noon",
                "afternoon",
                "evening",
            ):
                log.warning("问候句 %s 的 time_band 无效，按 any 处理：%s", line_id, band)
                band = "any"
            meme_names = tuple(
                dict.fromkeys(
                    str(name).strip()
                    for name in (item.get("meme_names") or [])
                    if isinstance(name, str) and name.strip()
                )
            )
            greetings.append(
                GreetingLine(
                    id=line_id,
                    text=text,
                    slot=slot,
                    weekdays=weekdays,
                    time_band=band,
                    meme_names=meme_names,
                    weight=max(0.05, float(item.get("weight", 1.0) or 1.0)),
                    enabled=item.get("enabled", True) is not False,
                )
            )
            seen_greeting_ids.add(line_id)

        disturbs: list[DisturbLine] = []
        seen_disturb_ids: set[str] = set()
        for item in raw.get("disturbs") or []:
            if not isinstance(item, dict):
                continue
            line_id = str(item.get("id") or "").strip()
            text = str(item.get("text") or "").strip()
            if not line_id or not text:
                log.warning("跳过无效小脾气句：%s", item)
                continue
            if line_id in seen_disturb_ids:
                log.warning("跳过重复小脾气句 ID：%s", line_id)
                continue
            triggers = tuple(
                dict.fromkeys(
                    str(trigger).strip()
                    for trigger in (item.get("triggers") or [])
                    if isinstance(trigger, str) and trigger.strip() in TRIGGERS
                )
            )
            meme_names = tuple(
                dict.fromkeys(
                    str(name).strip()
                    for name in (item.get("meme_names") or [])
                    if isinstance(name, str) and name.strip()
                )
            )
            disturbs.append(
                DisturbLine(
                    id=line_id,
                    text=text,
                    triggers=triggers,
                    meme_names=meme_names,
                    weight=max(0.05, float(item.get("weight", 1.0) or 1.0)),
                    enabled=item.get("enabled", True) is not False,
                )
            )
            seen_disturb_ids.add(line_id)

        fallbacks_raw = raw.get("fallbacks") or {}
        fallbacks = {
            str(key): str(value).strip()
            for key, value in fallbacks_raw.items()
            if isinstance(key, str) and isinstance(value, str) and value.strip()
        }
        safety_keywords = tuple(
            dict.fromkeys(
                str(word).strip()
                for word in (raw.get("safety_keywords") or [])
                if isinstance(word, str) and word.strip()
            )
        )
        safe_replies = tuple(
            dict.fromkeys(
                str(line).strip()
                for line in (raw.get("safe_replies") or [])
                if isinstance(line, str) and line.strip()
            )
        )
        return cls(
            path=path,
            greetings=tuple(greetings),
            disturbs=tuple(disturbs),
            fallbacks=fallbacks,
            safety_keywords=safety_keywords,
            safe_replies=safe_replies,
            rng=rng or random.Random(),
        )

    # ----- helpers -------------------------------------------------------
    @property
    def available(self) -> bool:
        return bool(self.greetings or self.disturbs or self.safe_replies)

    def _pick_meme(
        self,
        names: Sequence[str],
        available_memes: Iterable[str],
    ) -> str | None:
        allowed = set(available_memes)
        candidates = [name for name in names if name in allowed]
        if not candidates:
            return None
        return self.rng.choice(candidates)

    def _weighted_choice(
        self,
        items: Sequence[Any],
        usage: dict[str, dict[str, Any]],
        now: float,
    ) -> Any:
        weights: list[float] = []
        for item in items:
            weight = max(0.05, float(getattr(item, "weight", 1.0) or 1.0))
            last_used = (usage.get(getattr(item, "id", "")) or {}).get("last_used_at")
            if last_used is not None:
                age = max(0.0, now - float(last_used))
                if age < 1800:
                    weight *= 0.05
                elif age < 2 * 86400:
                    weight *= 0.2
                elif age < 7 * 86400:
                    weight *= 0.6
            weights.append(max(0.0001, weight))
        return self.rng.choices(list(items), weights=weights, k=1)[0]

    # ----- selection -----------------------------------------------------
    def select_greeting(
        self,
        slot: str,
        planned: datetime,
        *,
        usage: dict[str, dict[str, Any]] | None = None,
        available_memes: Iterable[str] = (),
        now: float | None = None,
    ) -> dict[str, Any] | None:
        """Pick a greeting for the planned local execution time.

        Returns ``{"line_id", "text", "meme"}``.  The fallback line has
        ``line_id=None``; ``None`` means there is no usable content at all.
        """

        usage = usage or {}
        now = now if now is not None else planned.timestamp()
        candidates = [line for line in self.greetings if line.matches(slot, planned)]
        if candidates:
            picked = self._weighted_choice(candidates, usage, now)
            return {
                "line_id": picked.id,
                "text": picked.text,
                "meme": self._pick_meme(picked.meme_names, available_memes),
            }
        fallback = self.fallbacks.get(slot)
        if fallback:
            return {"line_id": None, "text": fallback, "meme": None}
        return None

    def select_disturb(
        self,
        trigger: str,
        *,
        usage: dict[str, dict[str, Any]] | None = None,
        available_memes: Iterable[str] = (),
        now: float | None = None,
    ) -> dict[str, Any] | None:
        usage = usage or {}
        now = now if now is not None else 0.0
        candidates = [line for line in self.disturbs if line.matches(trigger)]
        if candidates:
            picked = self._weighted_choice(candidates, usage, now)
            return {
                "line_id": picked.id,
                "text": picked.text,
                "meme": self._pick_meme(picked.meme_names, available_memes),
            }
        fallback = self.fallbacks.get(SLOT_DISTURB)
        if fallback:
            return {"line_id": None, "text": fallback, "meme": None}
        return None

    def is_distress(self, text: str) -> bool:
        lowered = (text or "").lower()
        return bool(lowered and any(word.lower() in lowered for word in self.safety_keywords))

    def pick_safe_reply(self) -> str | None:
        if not self.safe_replies:
            return None
        return self.rng.choice(self.safe_replies)
