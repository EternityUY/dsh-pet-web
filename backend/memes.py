"""Data-driven, modular meme packs for chat replies and whispers.

Each module lives in ``assets/memes/packs/<id>/`` and carries its images plus a
``pack.json`` manifest.  A pack can provide its own display metadata, optional
``emotion_keywords`` and meme entries.  ``config.memes.packs`` selects which
modules are active; only active-pack entries are injected into chat/whisper
selection.  All valid packs are still exposed as a read-only library so the web
UI can keep rendering older messages after a module is disabled.

Each meme entry mirrors dsh-pet's idea of naming pictures and describing them
for the model, plus two fields that make a large pack manageable:

* ``emotions``: short emotion tags used to narrow hundreds of pictures down
  to a context-relevant candidate set before the model sees them.
* ``file`` / ``weight``: optional, so a pack can use subdirectories or boost
  commonly useful memes.

Selection is intentionally two-stage.  Local keyword detection is only a
cheap filter; the chat model still picks the final picture (and may choose
not to send one).  This keeps the token cost bounded as the pack grows.
"""

from __future__ import annotations

import json
import logging
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

from .config import MemesConfig

log = logging.getLogger("petweb.memes")

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif"}

# Emotion tag -> words that suggest that emotion is being expressed.
# This is a deliberately simple local first stage; it never replaces the
# model's judgement, it only decides which pictures enter the candidate list.
EMOTION_KEYWORDS: dict[str, tuple[str, ...]] = {
    "开心": ("哈哈", "开心", "高兴", "好耶", "太好了", "喜欢", "笑死", "嘿嘿", "嘻嘻", "快乐", "愉快"),
    "问候": ("你好", "早上好", "早安", "上午好", "下午好", "晚上好", "晚安", "嗨", "hello", "hi", "在吗", "在不在", "ciallo"),
    "可爱": ("可爱", "卖萌", "萌", "乖", "亲亲", "摸摸", "贴贴"),
    "得意": ("厉害", "牛", "真棒", "优秀", "点赞", "得意", "太强"),
    "夸奖": ("夸", "表扬", "优秀", "厉害", "太强", "真行"),
    "满足": ("满足", "吃饱", "惬意", "舒服", "收工", "下班", "好爽"),
    "懒": ("懒", "摸鱼", "摆烂", "不想动", "躺平", "躺"),
    "无语": ("无语", "服了", "离谱", "醉了", "沉默", "……", "。。。"),
    "敷衍": ("哦哦", "嗯嗯", "随便吧", "行吧", "好吧"),
    "吐槽": ("吐槽", "离谱", "好家伙", "不是吧", "啊这", "什么鬼"),
    "毒舌": ("毒舌", "嘴毒", "阴阳", "怼", "嫌弃"),
    "累": ("累", "疲惫", "心累", "撑不住", "好倦", "瘫", "休息", "歇"),
    "崩溃": ("崩溃", "疯了", "受不了", "炸了", "破防"),
    "难过": ("难过", "伤心", "哭", "委屈", "心碎", "呜呜", "唉", "难受", "失望", "emo"),
    "困": ("困", "想睡", "打瞌睡", "熬夜", "失眠"),
    "睡觉": ("睡觉", "晚安", "睡了", "去睡"),
    "压力": ("压力", "焦虑", "忙", "加班", "赶工", "考试", "作业", "deadline", "ddl"),
    "无奈": ("无奈", "算了", "随便", "没办法", "唉"),
    "自嘲": ("自嘲", "摆烂", "摸鱼", "没用", "我菜", "菜鸡", "咸鱼", "废物"),
    "馋": ("馋", "饿", "好香", "火锅", "奶茶", "宵夜", "夜宵", "零食"),
    "蹭饭": ("蹭饭", "去你家吃", "请客", "吃饭"),
    "预警": ("大事", "预警", "注意", "危险", "小心"),
    "兴奋": ("期待", "激动", "终于", "大的", "更新", "发布", "上线"),
    "玩梗": ("梗", "玩梗", "大药", "离谱"),
    "重磅": ("重磅", "猛料", "大消息"),
    "要东西": ("给我", "借我", "要钱", "红包", "保管", "送我"),
    "管账": ("余额", "账单", "花费", "token", "省钱", "记账"),
    "闲聊": ("闲聊", "聊天", "无聊", "在干嘛", "干嘛呢", "陪我聊"),
    "起哄": ("起哄", "发图", "资源", "来点", "求"),
    "生气": ("生气", "气死", "气人", "烦死", "讨厌", "滚", "骂", "发火", "怒了", "火大"),
    "惩罚": ("惩罚", "电死", "教训", "收拾"),
    "怼人": ("怼", "骂他", "喷他", "反击"),
    "嫌弃": ("嫌弃", "肉麻", "恶心", "病毒", "呕", "噫"),
    "嘴硬": ("嘴硬", "怎么滴", "不服", "就不", "哼"),
    "不服": ("不服", "凭什么", "怎么滴", "有本事", "才不"),
    "心虚": ("心虚", "完蛋", "完了", "闯祸", "删了", "搞砸", "糟糕", "忘了"),
    "闯祸": ("闯祸", "搞砸", "删了", "弄坏"),
    "困惑": ("什么意思", "不明白", "不懂", "为啥", "为什么", "怎么", "？", "?"),
    "翻车": ("翻车", "搞错", "认错字", "看错"),
    "催更": ("催更", "怎么还不", "什么时候更新", "更新呢"),
    "难题": ("难题", "不会", "证明", "考试", "作业", "太难", "教我"),
    "委屈": ("委屈", "欺负", "凶我", "训我"),
    "缺能力": ("多模态", "看图", "听不见", "瞎子", "没眼睛"),
    "认真": ("认真", "加油", "保证", "一定", "努力", "发誓"),
    "表态": ("表态", "立场", "保证", "发誓", "支持"),
}


@dataclass(frozen=True)
class MemeEntry:
    """One picture in the pool."""

    name: str
    url: str
    desc: str
    emotions: tuple[str, ...]
    weight: float = 1.0
    pack: str = ""


@dataclass(frozen=True)
class MemePack:
    """A named directory of meme entries and its emotion vocabulary."""

    id: str
    name: str
    description: str
    entries: tuple[MemeEntry, ...]
    keywords: dict[str, tuple[str, ...]]


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _iter_manifest_items(raw: object) -> Iterable[dict[str, Any]]:
    """Yield normalized entry dicts from either list or mapping manifests."""

    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                yield item
        return
    if not isinstance(raw, dict):
        return
    # Accept {"memes": [...]} / {"memes": {...}} as well as a bare mapping.
    if "memes" in raw:
        if isinstance(raw["memes"], (list, dict)):
            yield from _iter_manifest_items(raw["memes"])
        return
    for name, value in raw.items():
        if isinstance(value, str):
            yield {"name": str(name), "desc": value}
        elif isinstance(value, dict):
            item = dict(value)
            item.setdefault("name", str(name))
            yield item


class MemePool:
    """Loads and validates meme modules, and provides selection helpers."""

    def __init__(self, directory: Path, config: MemesConfig) -> None:
        self.directory = directory
        self.config = config
        self.packs: dict[str, MemePack] = {}
        self.active_packs: tuple[str, ...] = ()
        self.entries: list[MemeEntry] = []
        self._builtin_keywords: dict[str, tuple[str, ...]] = {
            tag: tuple(words) for tag, words in EMOTION_KEYWORDS.items()
        }
        self.keywords: dict[str, tuple[str, ...]] = dict(self._builtin_keywords)
        self._load()

    # ----- loading -------------------------------------------------------
    def _load(self) -> None:
        packs_dir = self.directory / "packs"
        if not packs_dir.is_dir():
            legacy = self.directory / "memes.json"
            if legacy.is_file():
                log.warning(
                    "忽略旧版表情清单 %s；请迁移到 packs/<模块>/pack.json",
                    legacy,
                )
            else:
                log.warning("没有表情包模块目录：%s", packs_dir)
            self._activate(self.config.packs)
            return

        for child in sorted(packs_dir.iterdir(), key=lambda path: path.name):
            if not child.is_dir() or child.name.startswith("."):
                continue
            pack = self._load_pack(child)
            if pack is not None:
                self.packs[pack.id] = pack
        self._activate(self.config.packs)

    def _load_pack(self, directory: Path) -> MemePack | None:
        manifest = directory / "pack.json"
        if not manifest.is_file():
            log.warning("表情包模块缺少 pack.json：%s", directory)
            return None
        try:
            raw = json.loads(manifest.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("表情包模块清单读取失败：%s", exc)
            return None
        if not isinstance(raw, dict):
            log.warning("表情包模块清单不是对象：%s", manifest)
            return None
        if not isinstance(raw.get("memes"), (list, dict)):
            log.warning("表情包模块清单缺少 memes 数组/映射：%s", manifest)
            return None

        pack_id = directory.name.strip()
        manifest_id = _text(raw.get("id"))
        if manifest_id and manifest_id != pack_id:
            log.warning(
                "表情包模块 id 与目录名不一致（%s != %s）：%s",
                manifest_id,
                pack_id,
                manifest,
            )
            return None

        name = _text(raw.get("name")) or pack_id
        description = _text(raw.get("description"))
        keywords = self._parse_emotion_keywords(raw)
        root = directory.resolve()
        seen: set[str] = set()
        entries: list[MemeEntry] = []
        for item in _iter_manifest_items(raw):
            if item.get("enabled") is False:
                continue
            entry_name = _text(item.get("name")) or _text(item.get("id"))
            desc = _text(item.get("desc")) or _text(item.get("description"))
            if not entry_name or not desc:
                log.warning(
                    "跳过表情包（模块 %s）：名称或描述为空（%s）",
                    pack_id,
                    entry_name or "?",
                )
                continue
            if entry_name in seen:
                log.warning(
                    "跳过表情包（模块 %s）：名称重复（%s）",
                    pack_id,
                    entry_name,
                )
                continue

            rel_text = _text(item.get("file")) or (entry_name + ".png")
            rel = Path(rel_text)
            if rel.is_absolute() or ".." in rel.parts:
                log.warning(
                    "跳过表情包 %s（模块 %s）：文件路径越界（%s）",
                    entry_name,
                    pack_id,
                    rel_text,
                )
                continue
            if rel.suffix.lower() not in IMAGE_SUFFIXES:
                log.warning(
                    "跳过表情包 %s（模块 %s）：不支持的图片格式（%s）",
                    entry_name,
                    pack_id,
                    rel_text,
                )
                continue
            target = (directory / rel).resolve()
            try:
                target.relative_to(root)
            except ValueError:
                log.warning(
                    "跳过表情包 %s（模块 %s）：文件不在模块目录内（%s）",
                    entry_name,
                    pack_id,
                    rel_text,
                )
                continue
            if not target.is_file():
                log.warning(
                    "跳过表情包 %s（模块 %s）：文件缺失（%s）",
                    entry_name,
                    pack_id,
                    rel_text,
                )
                continue

            emotions_raw = item.get("emotions") or item.get("emotion") or []
            if isinstance(emotions_raw, str):
                emotions = (emotions_raw.strip(),) if emotions_raw.strip() else ()
            elif isinstance(emotions_raw, (list, tuple)):
                emotions = tuple(
                    dict.fromkeys(
                        tag.strip()
                        for tag in emotions_raw
                        if isinstance(tag, str) and tag.strip()
                    )
                )
            else:
                emotions = ()
            try:
                weight = max(0.05, float(item.get("weight", 1.0)))
            except (TypeError, ValueError):
                weight = 1.0

            entries.append(
                MemeEntry(
                    name=entry_name,
                    url="/assets/memes/packs/" + _quote_path(f"{pack_id}/{rel_text}"),
                    desc=desc,
                    emotions=emotions,
                    weight=weight,
                    pack=pack_id,
                )
            )
            seen.add(entry_name)

        log.info("表情包模块已加载：%s（%s 张）", pack_id, len(entries))
        return MemePack(
            id=pack_id,
            name=name,
            description=description,
            entries=tuple(entries),
            keywords=keywords,
        )

    @staticmethod
    def _parse_emotion_keywords(raw: object) -> dict[str, tuple[str, ...]]:
        result: dict[str, tuple[str, ...]] = {}
        if not isinstance(raw, dict):
            return result
        custom = raw.get("emotion_keywords")
        if not isinstance(custom, dict):
            return result
        for raw_tag, raw_words in custom.items():
            tag = _text(raw_tag)
            if not tag:
                continue
            if isinstance(raw_words, str):
                raw_words = [raw_words]
            if not isinstance(raw_words, (list, tuple)):
                continue
            words = tuple(
                dict.fromkeys(
                    word.strip()
                    for word in raw_words
                    if isinstance(word, str) and word.strip()
                )
            )
            if not words:
                continue
            result[tag] = tuple(
                dict.fromkeys((*result.get(tag, ()), *words))
            )
        return result

    def _activate(self, requested: Iterable[str] | str | None) -> None:
        if requested is None:
            requested = []
        if isinstance(requested, str):
            requested = [requested]
        requested_ids = [_text(item) for item in requested]
        if "*" in requested_ids:
            active_ids = list(self.packs.keys())
        else:
            active_ids = []
            seen_ids: set[str] = set()
            for pack_id in requested_ids:
                if not pack_id or pack_id in seen_ids:
                    continue
                if pack_id not in self.packs:
                    log.warning("未知表情包模块：%s", pack_id)
                    continue
                active_ids.append(pack_id)
                seen_ids.add(pack_id)

        self.active_packs = tuple(active_ids)
        entries: list[MemeEntry] = []
        seen_names: set[str] = set()
        for pack_id in active_ids:
            for entry in self.packs[pack_id].entries:
                if entry.name in seen_names:
                    log.warning(
                        "跳过跨模块重名表情：%s（模块 %s）",
                        entry.name,
                        pack_id,
                    )
                    continue
                entries.append(entry)
                seen_names.add(entry.name)
        self.entries = entries

        keywords: dict[str, tuple[str, ...]] = {
            tag: tuple(words) for tag, words in self._builtin_keywords.items()
        }
        for pack_id in active_ids:
            for tag, words in self.packs[pack_id].keywords.items():
                keywords[tag] = tuple(
                    dict.fromkeys((*keywords.get(tag, ()), *words))
                )
        self.keywords = keywords

        log.info(
            "启用表情包模块：%s；共 %s 张",
            "、".join(active_ids) if active_ids else "（无）",
            len(entries),
        )

    def set_active_packs(self, pack_ids: Iterable[str]) -> tuple[str, ...]:
        """Switch active modules in this process; ``config.json`` is not rewritten."""

        self._activate(pack_ids)
        self.config.packs = list(self.active_packs)
        return self.active_packs

    @property
    def library(self) -> list[MemeEntry]:
        """All valid pack entries, including currently disabled modules."""

        return [
            entry for pack in self.packs.values() for entry in pack.entries
        ]

    def pack_list(self) -> list[dict[str, Any]]:
        """Public metadata for every discovered module."""

        active = set(self.active_packs)
        return [
            {
                "id": pack.id,
                "name": pack.name,
                "description": pack.description,
                "active": pack.id in active,
                "meme_count": len(pack.entries),
            }
            for pack in self.packs.values()
        ]

    # ----- read helpers --------------------------------------------------
    @property
    def names(self) -> tuple[str, ...]:
        return tuple(entry.name for entry in self.entries)

    def by_name(self, name: str) -> MemeEntry | None:
        key = _text(name)
        return next((entry for entry in self.entries if entry.name == key), None)

    def url_for(self, name: str) -> str:
        entry = self.by_name(name)
        return entry.url if entry else ""

    def public_list(self, *, all_entries: bool = False) -> list[dict[str, Any]]:
        """Browser-safe catalog for the UI and future gallery.

        ``all_entries`` returns every valid module's entries so old messages
        can still render after a module is disabled. Selection/prompt code
        should keep using ``entries`` (active modules only).
        """

        source = self.library if all_entries else self.entries
        return [
            {
                "name": entry.name,
                "url": entry.url,
                "description": entry.desc,
                "emotions": list(entry.emotions),
                "weight": entry.weight,
                "pack": entry.pack,
            }
            for entry in source
        ]

    @staticmethod
    def catalog(entries: Sequence[MemeEntry]) -> str:
        """One line per picture: name, emotion tags and the description for the model."""

        lines = []
        for entry in entries:
            tags = "、".join(entry.emotions)
            lines.append(
                f"- {entry.name}（{tags}）：{entry.desc}"
                if tags
                else f"- {entry.name}：{entry.desc}"
            )
        return "\n".join(lines)

    # ----- selection -----------------------------------------------------
    def detect_emotions(self, text: str) -> list[str]:
        lower = (text or "").lower()
        if not lower:
            return []
        scores: dict[str, int] = {}
        for emotion, words in self.keywords.items():
            hits = sum(1 for word in words if word.lower() in lower)
            if hits:
                scores[emotion] = hits
        return [tag for tag, _ in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))]

    def chat_candidates(self, text: str, limit: int | None = None) -> list[MemeEntry]:
        """Narrow the pack to at most ``limit`` entries for this turn.

        Matching emotion tags are ranked first; the rest fill the remaining
        slots in manifest order so the model still has options when the local
        keyword pass does not recognise the mood.
        """

        cfg = self.config
        if not (cfg.enabled and cfg.chat_enabled) or not self.entries:
            return []
        max_count = cfg.max_candidates if limit is None else int(limit)
        max_count = max(1, min(max_count, len(self.entries)))
        if len(self.entries) <= max_count:
            return list(self.entries)

        tags = self.detect_emotions(text)
        if not tags:
            return sorted(
                self.entries, key=lambda entry: entry.weight, reverse=True
            )[:max_count]

        tag_set = set(tags)

        def score(entry: MemeEntry) -> tuple[int, float]:
            return (sum(1 for tag in entry.emotions if tag in tag_set), entry.weight)

        ranked = sorted(self.entries, key=score, reverse=True)
        selected: list[MemeEntry] = []
        chosen: set[str] = set()
        for entry in ranked:
            if len(selected) >= max_count:
                break
            if tag_set.intersection(entry.emotions):
                selected.append(entry)
                chosen.add(entry.name)
        for entry in self.entries:
            if len(selected) >= max_count:
                break
            if entry.name not in chosen:
                selected.append(entry)
                chosen.add(entry.name)
        return selected

    def pick_random(
        self, exclude: str | None = None, rng: Any = random
    ) -> MemeEntry | None:
        if not self.entries:
            return None
        pool = [entry for entry in self.entries if entry.name != exclude] or list(self.entries)
        weights = [max(entry.weight, 0.05) for entry in pool]
        return rng.choices(pool, weights=weights, k=1)[0]

    def pick_for_emotions(
        self,
        emotions: Iterable[str],
        exclude: str | None = None,
        rng: Any = random,
    ) -> MemeEntry | None:
        tags = set(emotions)
        if not tags:
            return None
        matches = [
            entry for entry in self.entries if tags.intersection(entry.emotions)
        ]
        if not matches:
            return None
        pool = [entry for entry in matches if entry.name != exclude] or matches
        weights = [max(entry.weight, 0.05) for entry in pool]
        return rng.choices(pool, weights=weights, k=1)[0]


def _quote_path(path: str) -> str:
    """URL-encode a relative POSIX path while keeping folder separators."""

    from urllib.parse import quote

    return quote(path.replace("\\", "/"), safe="/")
