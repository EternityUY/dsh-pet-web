"""Animation pools and LLM-action metadata (ported from dsh-pet's config).

The names are the basenames of the webm/mov files in assets/.  The webm
assets are from the dsh-pet project; see ASSETS-NOTICE.md.
"""

from __future__ import annotations

import random

IDLE = ["待机呼吸休闲"]
CLICKS = [
    "点击回应-开心跃动",
    "点击回应-害羞惊讶",
    "点击回应-傲娇生气",
    "点击回应-挠痒咯咯笑",
    "点击回应-元气挥手",
]
DRAG = ["被鼠标拖拽悬空反馈"]
IMPACTS = ["碰撞回应-眩晕扶额"]
THINKING = "工作状态-思考冒泡"
SLEEP = {
    "start": "睡觉-开始",
    "loop": "睡觉-循环",
    "wake": "睡觉-起来",
}
TEMPER = "点击回应-傲娇生气"
WHISPER_ANIMATIONS = [
    "碎碎念-擦桌碎碎念",
    "碎碎念-发呆碎碎念",
    "碎碎念-对屏碎碎念",
]

# Head-window activities -> short "focused / enjoying" reactions for the pet.
# Names must exist in assets/.  The server picks one when a window opens and
# sends it with the window command; the client only plays what it receives.
ACTIVITY_ACTIONS = {
    "game": [
        "原地专心玩魔方",
        "下五子棋",
        "工作状态-忙碌点按",
        "工作状态-思考冒泡",
        "工作状态-雀跃庆祝",
    ],
    "music": [
        "悠闲哼歌",
        "轻快摇摆舞",
        "可爱宅舞",
        "优雅女仆舞",
    ],
    "video": [
        "工作状态-思考冒泡",
        "深度思考碎碎念",
        "悠闲哼歌",
        "轻快摇摆舞",
        "原地敲击桌面互动",
    ],
    "focus": [
        "原地专心玩魔方",
        "工作状态-忙碌点按",
        "工作状态-思考冒泡",
        "工作状态-清点归档",
        "深度思考碎碎念",
        "写代码",
    ],
    "enjoy": [
        "悠闲哼歌",
        "轻快摇摆舞",
        "点击回应-开心跃动",
        "工作状态-雀跃庆祝",
        "开心小跑",
    ],
}


def pick_activity_animation(activity: str | None) -> str | None:
    """Pick one playable reaction for a head-window activity."""

    names = ACTIVITY_ACTIONS.get(str(activity or "").strip().lower())
    return random.choice(names) if names else None


# Categories and weights are taken from the shipped dsh-pet config.
CATEGORIES = [
    {
        "id": "小动作",
        "weight": 20,
        "actions": [
            "悠闲哼歌",
            "超大伸懒腰",
            "原地敲击桌面互动",
            "原地重力下蹲压缩",
            "哈欠连天",
            "原地小憩沉眠",
            "女仆屈膝礼仪",
            "被吓一跳",
            "小幅度原地360度旋转展示",
            "偷吃零食被抓住",
            "用鲸鱼尾巴拍打地面",
            "打瞌睡被惊醒",
            "照镜子",
            "整体换装试色",
            "轻快记录",
            "写代码",
            "摇扇纳凉",
            "晨间刷牙",
        ],
    },
    {
        "id": "玩耍",
        "weight": 20,
        "actions": [
            "原地专心玩魔方",
            "原地蹲下玩玩具汽车",
            "鲸鱼吐泡泡特效",
            "原地跳跃抓碎头顶物品",
            "玩游戏气急败坏",
            "玩水枪",
            "小提琴演奏",
            "蓝鲸现世",
            "优雅女仆舞",
            "轻快摇摆舞",
            "可爱宅舞",
            "吹气球",
            "动物环绕",
            "放风筝",
            "拆礼物",
            "变鸽子",
            "扑克魔术",
            "抽陀螺",
            "吹笛子",
            "蝴蝶蜜蜂环绕头顶开花",
            "撸猫",
            "凭空生花",
            "骑木马",
            "三球抛接",
            "踢毽子",
            "下五子棋",
            "荡秋千",
        ],
    },
    {
        "id": "吃什么",
        "weight": 16,
        "actions": [
            "吃白饭",
            "大口吃零食",
            "吃Token",
            "吃早餐",
            "吃午餐",
            "吃晚餐",
            "吃冰淇淋融化",
            "吃大闸蟹",
            "吃糖葫芦",
            "吃长寿面",
            "吃西瓜",
            "涮火锅",
        ],
    },
    {
        "id": "时节",
        "weight": 14,
        "actions": [
            "被落叶淹没",
            "中秋赏月吃月饼",
            "堆雪人",
            "放烟花",
            "吃粽子",
            "吃年糕",
            "吃青团",
            "吃腊八粥",
            "吃重阳糕",
            "收红包",
            "写福字",
            "穿针乞巧",
            "舞狮头",
            "讨糖南瓜灯",
            "插茱萸赏菊",
            "放河灯",
            "萌化小幽灵",
            "装点圣诞树",
            "放孔明灯",
            "吃汤圆",
            "吃饺子",
        ],
    },
    {
        "id": "文字",
        "weight": 10,
        "actions": ["是啊，吃什么", "深度思考碎碎念"],
    },
]


def chat_action_names() -> list[str]:
    """Unique playable actions in config order; excludes idle/clicks/events."""

    out: list[str] = []
    for category in CATEGORIES:
        for name in category["actions"]:
            if name not in out:
                out.append(name)
    return out


def all_animation_names() -> list[str]:
    names: list[str] = []
    names.extend(IDLE)
    names.extend(CLICKS)
    names.extend(DRAG)
    names.extend(IMPACTS)
    names.extend(WHISPER_ANIMATIONS)
    names.extend(SLEEP.values())
    names.append(TEMPER)
    names.append(THINKING)
    for category in CATEGORIES:
        names.extend(category["actions"])
    for pool in ACTIVITY_ACTIONS.values():
        names.extend(pool)
    # preserve order, drop duplicates
    return list(dict.fromkeys(names))


def manifest() -> dict:
    return {
        "idle": IDLE,
        "clicks": CLICKS,
        "drag": DRAG,
        "impacts": IMPACTS,
        "whisper": WHISPER_ANIMATIONS,
        "thinking": THINKING,
        "sleep": SLEEP,
        "temper": TEMPER,
        "categories": CATEGORIES,
        "actions": chat_action_names(),
        "activities": ACTIVITY_ACTIONS,
        "click_sound": "/assets/sound/click-duck.wav",
    }
