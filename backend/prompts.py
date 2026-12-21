"""Prompt composition and reply parsing.

This mirrors the useful parts of dsh-pet's host-side persona/chat/action
handling: one shared persona, a local-time background line, a history window
with timestamps, and optional [动作:名称] markers picked by the model.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Iterable

# Python weekday(): Monday=0 ... Sunday=6.  These tables use JS getDay() ordering
# (Sunday=0) to stay comparable with dsh-pet's wording.
WEEKDAYS = ["星期日", "星期一", "星期二", "星期三", "星期四", "星期五", "星期六"]
SLOTS = [
    (23, "深夜"),
    (19, "晚上"),
    (17, "傍晚"),
    (13, "下午"),
    (11, "中午"),
    (9, "上午"),
    (7, "早上"),
    (5, "清晨"),
    (0, "凌晨"),
]

HISTORY_TIMES_LINE = (
    "【历史】对话记录里，主人的话前面标着 [月日 时:分]，那是那句话发生的时刻；"
    "它只是记录里的时间标注，不是你的说话格式。判断“多久以前”“隔了几天”时按它换算，"
    "别把隔了很久的话当成刚说过的。你的回复直接从正文开始，不要写时间、不要加方括号前缀。"
)

WHISPER_INSTRUCTION = "随便说一句日常碎碎念，一句就好，20 字以内。"

SCHEDULE_TOOL_INSTRUCTION = (
    "\n\n[日程工具] 你可以用 schedule_get_context / schedule_list_events / "
    "schedule_create_event / schedule_update_event / schedule_cancel_event "
    "查询、创建、修改、取消宠物的日程和提醒。"
    "用户要求“提醒我”“明天叫我”“以后每天/每周……”或修改/取消已有日程时使用；"
    "只是问时间/星期、或要改夜间作息等核心设置时不要用。"
    "必须走工具，时间必须绝对且在未来，创建前先查重；"
    "系统核心事件受保护；不确定时间/目标时先问用户，不要猜。"
    "写成功后用简短中文告诉用户什么时间做什么，不要描述工具参数。"
)
HISTORY_STAMP_GAP_MS = 30 * 60 * 1000


def _slot_of(hour: int) -> str:
    for start, slot in SLOTS:
        if hour >= start:
            return slot
    return "凌晨"


def time_context(now: datetime) -> str:
    """A short local-time background line; no weather or holidays yet."""

    js_day = (now.weekday() + 1) % 7
    day_kind = "周末" if js_day in (0, 6) else "工作日"
    return (
        "【当下】现在是"
        f"{now.year}年{now.month}月{now.day}日{WEEKDAYS[js_day]} "
        f"{now:%H:%M}，{_slot_of(now.hour)}，{day_kind}。"
        "这只是背景，不必刻意报时，也别句句都提节日——多数时候正常说话就好，"
        "真贴切时才顺口带一句。"
    )


def history_stamp(ts: float, now: datetime) -> str:
    """Return `[月日 时:分]` content without brackets, or a year for old rows."""

    try:
        at = datetime.fromtimestamp(ts)
    except (OverflowError, OSError, ValueError):
        return ""
    date = f"{at.year}年" if at.year != now.year else ""
    return f"{date}{at.month}月{at.day}日 {at:%H:%M}"


def system_prompt(
    persona: str,
    name: str,
    now: datetime,
    *,
    history_times: bool = False,
) -> str:
    """Assemble the shared persona system prompt (persona + name + time)."""

    lines: list[str] = []
    if persona.strip():
        lines.append(persona.strip())
    if name.strip():
        lines.append(f"你的名字是“{name.strip()}”。")
    lines.append(time_context(now))
    if history_times:
        lines.append(HISTORY_TIMES_LINE)
    return "\n".join(lines)


def _history_content(
    message: dict[str, Any],
    *,
    include_meme: bool = True,
    allowed_memes: set[str] | None = None,
) -> str:
    content = str(message.get("content") or "")
    if message.get("role") == "assistant":
        if message.get("action"):
            content += f"\n[动作:{message['action']}]"
        meme = message.get("meme")
        if include_meme and meme and (allowed_memes is None or meme in allowed_memes):
            content += f"\n[图:{meme}]"
    return content


def build_history_messages(
    history: Iterable[dict[str, Any]],
    now: datetime,
    *,
    include_meme: bool = True,
    allowed_memes: set[str] | None = None,
) -> list[dict[str, str]]:
    """Convert stored chat rows into OpenAI-style messages.

    Only user messages get an old-timestamp prefix (the same reason as
    dsh-pet: models otherwise copy the format into their own replies).
    Assistant memes are replayed as ``[图:名称]`` so the model knows which
    picture it used last turn, the same contract as dsh-pet's chat memory.
    When a pack is disabled, pass its active names via ``allowed_memes`` so
    old pictures from that pack are not injected into the prompt again.
    """

    now_ms = now.timestamp() * 1000
    out: list[dict[str, str]] = []
    for message in history:
        role = message.get("role")
        if role not in ("user", "assistant"):
            continue
        content = _history_content(
            message,
            include_meme=include_meme,
            allowed_memes=allowed_memes,
        )
        if role == "user":
            created = message.get("created_at")
            if isinstance(created, (int, float)):
                created_ms = float(created) * 1000
                if now_ms - created_ms > HISTORY_STAMP_GAP_MS:
                    stamp = history_stamp(float(created), now)
                    if stamp:
                        content = f"[{stamp}] {content}"
        out.append({"role": role, "content": content})
    return out


def action_instruction(names: list[str]) -> str:
    if not names:
        return ""
    return (
        "\n\n[动作] 回复结尾可选做一个动作给用户看，从下列清单里挑最贴合当前语境的：\n"
        + "\n".join(f"- {name}" for name in names)
        + "\n挑中就在回复最后另起一行写 [动作:名称]（名称原样照抄）；"
        "没有合适的就完全不要写这个标记。"
    )


def meme_instruction(catalog: str) -> str:
    """Instruction for letting the chat model pick one meme by description."""

    if not catalog.strip():
        return ""
    return (
        "\n\n[配图] 回复结尾可选附一张表情包给用户看，从下列清单里挑最贴合当前语境的：\n"
        + catalog
        + "\n挑中就在回复最后另起一行写 [图:名称]（名称原样照抄）；"
        "没有合适的就完全不要写这个标记。"
    )


def whisper_meme_instruction(description: str) -> str:
    """Hint for a whisper that already picked a picture."""

    text = (description or "").strip()
    if not text:
        return ""
    return (
        "\n这次碎碎念会配一张表情包，画面描述："
        + text
        + "。让这句话贴合这张图的情绪，但直接说一句自然的话，不要描述图片，也不要写任何标记。"
    )


_ACTION_TAG = re.compile(r"\[动作[:：]\s*([^\]\n]+?)\s*\]")
_MEME_TAG = re.compile(r"\[图[:：]\s*([^\]\n]+?)\s*\]\s*$")


def extract_chat_action(text: str, names: Iterable[str]) -> tuple[str, str | None]:
    """Strip all action markers and return the first valid action name."""

    allowed = set(names)
    action: str | None = None
    tagged = False

    def repl(match: re.Match[str]) -> str:
        nonlocal action, tagged
        tagged = True
        name = match.group(1).strip()
        if action is None and name in allowed:
            action = name
        return ""

    cleaned = _ACTION_TAG.sub(repl, text or "")
    if not tagged:
        return text or "", None
    cleaned = re.sub(r"[ \t]+$", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\n{2,}", "\n", cleaned).strip()
    return cleaned, action


def strip_action_tags(text: str) -> str:
    """Remove action and meme markers (for speech and display hygiene)."""

    cleaned = _MEME_TAG.sub("", text or "")
    return re.sub(r"\n{2,}", "\n", _ACTION_TAG.sub("", cleaned)).strip()


def extract_chat_meme(text: str, names: Iterable[str]) -> tuple[str, str | None]:
    """Strip a trailing ``[图:名称]`` marker and return the valid meme name.

    Like dsh-pet, only the marker at the end of the reply is recognised.  The
    marker is always removed so an unknown/hallucinated name never leaks into
    the user-visible text; an unknown name simply becomes ``None``.
    """

    allowed = set(names)
    meme: str | None = None
    original = text or ""

    def repl(match: re.Match[str]) -> str:
        nonlocal meme
        name = match.group(1).strip()
        if meme is None and name in allowed:
            meme = name
        return ""

    cleaned = _MEME_TAG.sub(repl, original)
    if cleaned == original:
        return original, None
    cleaned = re.sub(r"[ \t]+$", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\n{2,}", "\n", cleaned).strip()
    return cleaned, meme


def clean_whisper(text: str) -> str:
    """Normalize a generated whisper into one tidy bubble line."""

    cleaned = strip_action_tags(text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = cleaned.strip('"“”\'‘’')
    if len(cleaned) > 160:
        cleaned = cleaned[:159].rstrip() + "…"
    return cleaned
