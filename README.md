# 大肥鱼 Web 宠物 · dsh-pet-web

把 `dsh-pet` 的透明动画宠物搬进了浏览器，做成一个可以在局域网里用手机、平板、电脑一起玩的 Web 服务。

- 115 个透明动画：待机呼吸、点击反应、拖拽悬空、碰撞眩晕、随机小动作、思考、碎碎念
- 可拖拽、可抛起，会重力下落和轻轻弹跳
- 接 DeepSeek，聊天有 SQLite 长期记忆
- 会自己定时“碎碎念”，也可以手动点 `💭 碎碎念`
- **表情包**：27 张 dsh-pet 原版表情，按情绪配图；头顶气泡和聊天记录都会显示，聊天里的图片可以点开看大图
- Edge TTS 中文语音；失败时自动退回浏览器 `speechSynthesis`
- **SenseVoice 语音输入**：电脑本机可直接开麦说话；手机 HTTP 页面走系统录音/音频文件上传
- **夜间模式**：到点晚安/早安、全局静音、睡觉动画、夜间打扰小脾气；周末晚起时间独立
- **日程系统**：事件模板/实例/日志三层、确定性补发、随机事件预案，以及模型日程工具（提醒/固定消息）
- **日程查看与桌宠小本本**：页面右下角 `📒 日程` 打开只读查看器，可切换昨日/今天/明天/后天；空闲时桌宠会自己翻头顶小本本，固定尺寸、始终在头顶，先看今天再看明天，循环思考动画，悬停或按住会暂停，内部事件字号更小
- **壁纸池与头顶抽奖**：维持 5 张必应静态 + 5 张动态（含永久内置海面）的最佳努力；旧静态 3 天、旧动态 5 天自动归档到 `data/wallpapers/archive/`；动态壁纸由模型生成可运行的 HTML/CSS/Canvas，并在沙箱 iframe 中播放；抽奖时头顶显示 10 张缩略图，抽中哪张换哪张
- **调试面板**：`🧪 调试` 只调用统一事件接口，延迟由事件 `scheduled_at` 控制（默认 5 秒）；可触发翻日程、随机动作、随机音乐/视频、换背景、打开头顶窗口、只刷新静态壁纸
- **头顶活动联动**：打开游戏/音乐/视频窗口时，桌宠会随机做一段 10 秒的专注/享受动作（玩魔方、下五子棋、哼歌、摇摆、思考等），窗口关闭时立即收住；任意自定义网页窗口也能用 `activity` 指定 `game/music/video/focus/enjoy`
- 多设备同步：一台设备发消息，其他设备也会看到气泡和聊天记录
- 纯 FastAPI + 原生 HTML/CSS/JS，无 Node 构建步骤

## 架构：统一事件与头顶窗口

> 下图对应 [plan/unified-event-plan.md](plan/unified-event-plan.md) 已落地的统一事件架构。

```mermaid
flowchart TB
  subgraph CLIENT["浏览器客户端（手机 / 平板 / 电脑，多标签）"]
    PET["桌宠 / 气泡 / 动画 / 音频"]
    HOST["HeadWindowHost<br/>单窗口 · TTL · latest_window"]
    DOM["原生 App<br/>日程本 / 壁纸抽奖"]
    WEB["iframe App<br/>任意 URL · 无 sandbox"]
    HOST --> DOM
    HOST --> WEB
    HOST --> PET
  end

  subgraph SERVER["FastAPI 服务端"]
    API["HTTP API<br/>/api/state · /api/chat · /api/debug/events/request"]
    SVC["PetService<br/>会话 · 消息 · 即时交互"]
    ENG["ScheduleEngine（唯一调度）<br/>Planner + Dispatcher + ambient 链"]
    EXEC["ActionExecutor（唯一动作实现）"]
    EXT["WallpaperService · LLM · TTS · ASR"]
  end

  DB[("SQLite<br/>event_definitions<br/>event_occurrences（origin）<br/>event_logs")]

  CLIENT -->|"每 2 秒 /api/state<br/>上报 visible + ready"| API
  API -->|"即时请求"| SVC
  API -->|"调试事件 origin=debug"| ENG
  SVC -->|"聊天 / 点击"| EXEC
  ENG -->|"到点 occurrence"| EXEC
  ENG -->|"写事件 / 最多一条 pending ambient"| DB
  DB -->|"到期事件"| ENG
  EXEC -->|"执行结果 / 日志"| DB
  EXEC --> EXT
  EXT --> EXEC
  EXEC -->|"latest_bubble / latest_animation / latest_window"| API
  API -->|"最新值 · 不 ack / 不补发"| CLIENT
```

### 架构要点

- **一个调度器**：`ScheduleEngine` 里的 Planner 负责固定事件，Dispatcher 只负责到点执行；高频 ambient 由同一个引擎里的链式调度生成，最多只有一条 pending。
- **一个动作层**：`ActionExecutor` 是唯一动作实现。定时、调试、ambient 走 `Dispatcher -> occurrence -> ActionExecutor`；聊天、点击、拖动等即时交互直接进入同一个执行层或前端表现层，不写事件表。
- **事件表是台账**：`event_definitions -> event_occurrences -> event_logs`，`origin` 标明 `schedule / ambient / debug / model / user`。
- **head window**：服务端通过 `latest_window` 下发最新头顶窗口命令（含可选的联动动作名）；浏览器 `HeadWindowHost` 同一时间只显示一个窗口，支持原生 App 和宽松 iframe（任意 URL、不设 sandbox），打开时播放服务端选好的专注/享受动作，关闭时收住。
- **推送不追求可靠队列**：`/api/state` 每 2 秒轮询；窗口、动画、气泡都按 `latest_*` 最新值处理，不做 ack、不补发，错过就错过；多客户端、多 tab 不做强同步。
- **客户端只上报 `visible` / `ready`**：ambient 只要任意一个可见 ready 客户端就触发，其他客户端自己跳过。
- **旧前端随机定时器已删除**：随机动作、翻日程、换背景、调试执行都由服务端事件驱动；浏览器只负责显示 `latest_*`。

## 启动

### 1. 安装依赖

本机已使用 Anaconda 的 Python 跑通：

```powershell
C:\Users\uygm2\Anaconda3\python.exe -m pip install -r requirements.txt
```

> `edge-tts` 需要 **7.4.2 或更新版本**。旧版会因微软的 `Sec-MS-GEC` 校验返回 403。

语音识别使用 `sherpa-onnx` + SenseVoice。本地模型放在 `models/sensevoice/`（`model.int8.onnx` 约 228 MB）。为了控制仓库体积，**Git 仓库不提交这个 ONNX 文件**（`.gitignore` 已忽略），新克隆的项目需要从 Open-LLM-VTuber 的 `models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/` 复制 `model.int8.onnx` 过来；`tokens.txt` 和 `LICENSE` 已随仓库提供。

### 2. 配置模型 Key

复制 `.env.example` 为 `.env`，填入 DeepSeek Key：

```ini
DEEPSEEK_API_KEY=sk-你的key
```

Key 只保存在服务端，不会下发给浏览器；`/static` 只挂载 `web/` 目录。

### 3. 启动

双击 `start.bat`，或在项目目录执行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\start.ps1
```

启动成功后终端会打印：

```text
本机打开        http://127.0.0.1:8765/
手机/平板打开   http://192.168.101.12:8765/
```

手机和电脑连同一个 Wi-Fi，直接打开第二个地址即可。IP 以你启动时横幅里的实际地址为准；如果换了网络，IP 会变。

Windows 第一次启动可能会弹防火墙提示，选择“允许访问”（专用/公用都勾上）。本机已经给 `Anaconda3\python.exe` 放行过 **Public** 入站。

## 语音输入怎么用

麦克风按钮在输入框右边。

- **电脑本机** `http://127.0.0.1:8765/`：属于浏览器认可的“安全上下文”，点麦克风会直接申请麦克风权限。允许后开始录音，再点一下结束；SenseVoice 转成文字后会自动发送。
- **手机/平板** `http://192.168.101.12:8765/`：这是 HTTP 局域网地址，浏览器会禁用 `navigator.mediaDevices.getUserMedia`，所以网页不能直接开麦。点麦克风会打开系统录音/文件选择（不同手机界面不一样），录一段或选一个音频文件，上传后同样会转文字并自动发送。
- 录音最长 30 秒，服务端用 CPU 识别；第一次启动会加载模型，约 2 秒。
- 如果要在手机浏览器里“点一下就直接说话”，需要 HTTPS；等后面把 TLS 加上即可。当前 HTTP 方案只是用系统录音上传绕过限制。

## 夜间模式与日程

`config.json` 里的 `night` 段控制入睡/起床时间：

```json
"night": {
  "enabled": true,
  "start": "00:00",
  "weekday_end": "07:40",
  "weekend_end": "12:00",
  "mute_buffer_sec": 300,
  "disturb_mute_delay_sec": 600,
  "disturb_cooldown_sec": 50,
  "disturb_max_per_night": 30
}
```

- 夜间事件链：`night.enter` + 晚安 → `mute.start` 打开全局静音并播放睡觉动画 → `mute.end` 解除静音 → `night.exit` + 早安。
- 跨午夜时晚安按入睡日期、早安按起床日期；周末起床用 `weekend_end`。`start` 和 `end` 构成有效区间，且夜间时长必须大于 `2×mute_buffer_sec`。
- 静音期间前端拦截 TTS、点击音、手动朗读（包括 `force`），服务端 `/api/tts` 也会拒绝。用户自己的声音开关仍然保留，实际发声 = `soundEnabled && !全局静音`。
- 夜间聊天、语音输入、点击、拖拽、手动碎碎念、手动随机动作不调 LLM，改为固定“小脾气”句 + 表情；`mute.start` 前被打扰会把静音推迟 10 分钟。求助/不适类关键词会改用温和短句。
- 晚安/早安句在 `content/sentences.json` 中维护，按星期与时段筛选，每天可用 10 条晚安 + 10 条早安；改完重启生效。

日程数据保存到 SQLite 的 `event_definitions` / `event_occurrences` / `event_logs`：

- 固定夜间事件、维护清理事件由系统生成；模型只能创建/修改/取消 `reminder` 和 `message.fixed`。
- 问候在准备阶段从句子池选好并固化，不调模型；错过 grace 的问候不补发。
- 用户提醒错过 grace 后在 `schedule.reminder_resend_window_sec` 窗口内生成补发实例，等待页面活跃且未静音时执行。
- 自主随机动作由服务端 ambient 链生成，不再依赖前端定时器。链按 `pet.random_action_min_sec` / `pet.random_action_max_sec` 间隔，从上一条 ambient 终态续排；最多只有一条 pending ambient（数据库部分唯一索引兜底）。夜间、静音、没有可见且 ready 的客户端时暂停，恢复后继续。
- ambient 动作权重来自 `pet.schedule_browse_chance`、`pet.wallpaper_change_chance`、`pet.headwindow_chance`，剩余概率做普通随机动作；`schedule.random_events_enabled` 仍只控制每日随机事件预案，和 ambient 是两套预案。
- 模型日程工具默认开启，每天最多创建 `schedule.model_daily_create_limit` 条；`schedule.model_tools_enabled=false` 可关闭。
- 查看日程：点击页面底部 `📒 日程`（在 `💬 对话记录` 右边）打开只读查看器，按昨日/今天/明天/后天切换。它直接读 `event_occurrences`，系统内部的夜间/静音/维护事件也会显示；`origin=ambient` 默认隐藏，debug 接口可加 `include_ambient=true` 查看。
- 桌宠小本本：ambient 选中“翻日程”时由服务端事件打开头顶窗口，先翻今天再翻明天，自动滑一段停一下；鼠标悬停或手指按住会暂停，移开继续，翻完自动收起。日程为空时不会打开。
- 调试：`🧪 调试` 打开调试面板，只请求服务端事件（origin=debug），默认 5 秒后由 Dispatcher 执行；可触发翻日程、随机动作、随机音乐/视频、换背景、打开指定/随机窗口、只刷新静态壁纸；连续点击会各自生成事件，受 pending 上限和频率限制。调试入口不再限制本机，也不使用 token：局域网内能访问到服务的设备都可以打开调试面板并触发事件；不想开放时把 `debug.enabled` 设为 `false`。
- 回归测试：`python -m unittest discover -s tests`；测试使用临时 SQLite，不会碰 `data/pet.db`。

## 壁纸池与头顶抽奖

壁纸数据在 `data/wallpapers/`（不随 Git 提交）：

- `pool.json`：当前壁纸、图库条目和归档记录；`active/static/` 放必应静态图，`active/dynamic/` 放模型生成的动态 HTML，`archive/` 放过期旧图（文件名只使用英文/ASCII）。
- 目标池：5 张静态 + 5 张动态。内置“深海气泡”永久保留并计入 1 张动态；其余动态由 DeepSeek 生成自包含 HTML/CSS/JS/Canvas，首次生成后长期保留，超过 `wallpaper.dynamic_max_age_days`（默认 5 天）后归档。
- 静态壁纸同时拉取必应归档接口的 `idx=0` 与 `idx=8` 两页，默认 3 天过期；过期不删除，归档保留。必应超时或不足时，会用模型生成的动态壁纸补足空位。
- 正常换背景只使用当前图库；如果发现非当前壁纸过期或池子不满，会安排一条“更新壁纸”日程事件（`system.wallpaper_refresh` / `wallpaper.refresh`），延迟 `wallpaper.refresh_delay_sec`（默认 300 秒）异步执行，本次先用旧图库。
- 自动/调试换背景统一走 `wallpaper.draw` 事件：服务端按 occurrence key 做幂等抽奖，只抽一次，把 `selected + items` 放进 `latest_window` 命令；所有客户端显示同一结果，客户端不再自己读取 current 判断中奖。
- 调试勾选“触发更新壁纸”时，先同步刷新静态图库（必应）再抽；不勾选则只抽现有背景。动态壁纸始终通过 `sandbox="allow-scripts"` 的 iframe 播放，并注入 CSP，禁止联网、存储和跳转。
- 换壁纸成功后，抽奖卡片收起，桌宠会播放“点击回应-开心跃动”（缺失时依次回退到挠痒咯咯笑、元气挥手）；如果当时正在聊天、拖拽或睡觉，不会打断当前状态。

## 换成人设“小千”

默认人设是 dsh-pet 自带的蓝发小女仆。想换成你之前定的傲娇猫娘“小千”，只改 `config.json` 的 `pet` 段，不用改代码：

```json
"pet": {
  "name": "小千",
  "persona": "你是主人电脑里的二次元傲娇猫娘，名字叫小千。说话自然、短短一句，偶尔嘴硬但很黏主人；不要提你是 AI。",
  "memory_rounds": 10
}
```

改完重启服务。`memory_rounds` 是带给模型的历史轮数；聊天记录本身会一直留在 `data/pet.db` 里。

## 表情包模块

表情包按模块放在 `assets/memes/packs/<模块名>/`，每个目录里有自己的 `pack.json` 和图片。程序只会把 `config.json` 里 `memes.packs` 选中的模块注入聊天、碎碎念和情绪兜底；没选中的模块仍会加载到“图片库”里用于显示旧消息，但不会给模型看，也不会被自动挑选。这样蓝毛小女仆、丛雨等素材不会混在一起。

当前仓库默认带 `maid` 模块（原版 27 张）。其他模块如果本地存在，也按同样结构放在 `assets/memes/packs/<模块名>/`；未提交的素材不会出现在 Git 里。

每个模块的 `pack.json` 顶层字段：

```json
{
  "id": "maid",
  "name": "蓝毛小女仆",
  "description": "模块说明，给设置/展示用",
  "emotion_keywords": { "害羞": ["害羞", "脸红"] },
  "memes": [ ... ]
}
```

`id` 必须和目录名一致；不写时按目录名。`memes` 必填（数组或 `名称 -> 描述` 映射），缺失的模块会被跳过并写日志。`memes` 条目和以前一样：

```json
{
  "name": "无语",
  "file": "无语.png",
  "desc": "画面描述，给模型看",
  "emotions": ["无语", "敷衍"],
  "weight": 1.0
}
```

`file` 可以省略，默认是 `<name>.png`；可以写模块目录下的子目录，但不能跳出模块目录。`name` 在所有会同时启用的模块里必须唯一，否则后加载的同名条目会被跳过并写日志。

启用哪些模块：

```json
"memes": {
  "packs": ["maid"]
}
```

- `["maid"]`：只用蓝毛小女仆
- `["<模块名>"]`：只用指定模块
- `["maid", "<模块名>"]`：混合，按列表顺序
- `["*"]`：所有已发现的模块
- `[]`：不启用任何模块（图片库还在，只是不参与选图/注入）

配置里写了但本地不存在的模块会被跳过并写日志，不影响其他模块。

改完 `config.json` 重启服务生效。后端保留了 `MemePool.set_active_packs()`，方便程序运行时切换；当前没有做网页设置面板。

选图有三条路：

1. **聊天**：模型看到当前启用模块的候选清单后，在回复末尾写 `[图:名称]`。服务端校验名称、剥掉标记，把图片名存进消息的 `meme` 字段。
2. **情绪兜底**：模型没选时，如果用户消息或回复命中当前启用模块的情绪关键词，会按配置概率再补一张；默认概率 40%，冷却 15 秒，不额外调用模型。
3. **碎碎念**：从当前启用模块里随机挑一张，把画面描述告诉模型，让这句话贴合图片。

表情包很多时不会一次全塞给模型：有情绪命中时按关键词筛出最相关的 `max_candidates` 张（默认 30），没命中时按 `weight` 取前 30 张，再由模型选。所以 `desc` 写短一点、`emotions` 写准一点最重要。`name` 必须唯一，模型靠它回传。混用多个模块时，如果总条目数超过 `max_candidates`，每轮只会给模型最多这么多张；想让全部模块都进入候选，就把 `max_candidates` 调到不小于模块总条目数。`pack.json` 的 `memes` 也兼容 dsh-pet 的 `名称 -> 描述` 映射写法（例如 `"memes": {"无语": "描述"}`）。

新情绪也可以不改代码：在对应模块的 `pack.json` 顶层加 `emotion_keywords`，例如 `maid` 模块已经预置了 `"害羞": ["害羞", "脸红", "不好意思", "别看我"]`；以后哪张图的 `emotions` 写了 `"害羞"`，这些词就会参与筛选。内置情绪词仍在 `backend/memes.py` 的 `EMOTION_KEYWORDS`。每个模块的关键词只在模块启用时生效。

`GET /api/memes` 现在返回：

- `memes`：当前启用模块的条目（模型注入用这些）
- `library`：所有已加载模块的条目，前端用它显示历史消息里已经发过的图；某个模块被关掉后旧图仍能显示
- `packs`：每个模块的 `id/name/description/active/meme_count`
- `active_packs`：当前启用的模块 id

前端头顶气泡和聊天消息都会显示表情包；聊天里的图点一下可以看大图。气泡始终保持在人物上方：屏幕高度不够时会向下压到人物头顶区域并允许覆盖人物，不会再翻到人物脚下；表情图最高按 `30dvh / 240px` 收缩，横屏也不会把气泡顶出舞台。历史里来自已禁用模块的图仍会显示，但不会再把 `[图:名称]` 注入后续 prompt。

新增单张表情：放进 `assets/memes/packs/<模块>/`，在对应 `pack.json` 的 `memes` 里加一条，重启服务。

### 新增人物模块

以新增角色 `yuki` 为例，不需要改代码：

1. 建目录 `assets/memes/packs/yuki/`，把图片放进去。
2. 同目录写 `pack.json`，`id` 必须和目录名一致：

```json
{
  "id": "yuki",
  "name": "雪",
  "description": "雪的表情包",
  "emotion_keywords": { "开心": ["开心", "高兴"] },
  "memes": [
    {
      "name": "雪开心",
      "file": "雪开心.png",
      "desc": "雪在笑，适合开心时用",
      "emotions": ["开心"],
      "weight": 1.0
    }
  ]
}
```

3. 在 `config.json` 的 `memes.packs` 里加 `"yuki"`，重启服务。
4. 如果角色也要换，改 `config.json` 的 `pet.name` / `pet.persona`。
5. 启用模块多了以后，把 `max_candidates` 调到不小于启用模块的总条目数，否则每轮只会给模型最多这个数量。
6. 不打算公开的版权素材继续放本地并加入本地 Git 排除；要提交前先确认授权。

`config.json` 的 `memes` 段可以单独关掉聊天选图、碎碎念配图或情绪兜底，也可以调概率、冷却和候选数量。

## 常用配置

`config.json`：

| 字段 | 说明 |
| --- | --- |
| `server.host` / `server.port` | 默认 `0.0.0.0:8765`，手机访问必须保持 `0.0.0.0` |
| `pet.name` / `pet.persona` | 宠物名字和人设 |
| `pet.whisper_enabled` | 是否自动碎碎念 |
| `pet.whisper_interval_sec` | 自动碎碎念间隔，默认 300 秒 |
| `pet.random_action_min_sec/max_sec` | 随机小动作间隔 |
| `pet.schedule_browse_chance` | ambient 每次选择“翻日程”的概率，默认 `0.18`，`0` 可关闭 |
| `pet.wallpaper_change_chance` | ambient 每次选择“换背景”的概率，默认 `0.10`，`0` 可关闭 |
| `pet.headwindow_chance` | ambient 每次选择“打开头顶窗口”的概率，默认 `0.10`，`0` 可关闭 |
| `ambient.ambient_max_delay_sec` / `ambient_guard_sec` | ambient 随机间隔上限与事件空位保护秒数 |
| `ambient.window_min_gap_sec` | 两次窗口类 ambient 之间的最小间隔，默认 `20` 秒 |
| `headwindow.enabled` / `ttl_sec` | 头顶窗口总开关与默认 TTL |
| `headwindow.auto_media` | 是否自动发现 `content/media/` 下的音乐/视频，默认 `true` |
| `headwindow.apps` | 自定义头顶 App 列表，见下方说明 |
| `headwindow.apps[].visualizer` | 音乐 App 是否使用频谱窗口，默认 `true`；`false` 保留普通 `<audio controls>` |
| `debug.enabled` / `max_pending` / `max_requests_per_minute` | 调试入口开关、pending 上限、每分钟频率上限；不再限制本机或使用远程令牌 |
| `debug.max_pending` / `max_requests_per_minute` | 调试事件 pending 上限与频率限制 |
| `pet.click_sound_enabled/volume` | 点击音效 |
| `llm.model` | 默认 `deepseek-flash`；不要用 `deepseek-pro` |
| `voice.enabled` | 总语音开关 |
| `voice.whisper_enabled` | 碎碎念是否自动朗读 |
| `voice.name` | 默认 `zh-CN-XiaoyiNeural`，可选 `voices` 列表里的音色 |
| `asr.enabled` | 语音输入总开关 |
| `asr.model_path` / `asr.tokens_path` | SenseVoice 模型和词表路径，默认 `models/sensevoice/` |
| `asr.num_threads` | CPU 识别线程数，默认 2 |
| `asr.max_seconds` | 单段录音上限，默认 30 秒 |
| `night.enabled` | 夜间模式总开关 |
| `night.start` / `weekday_end` / `weekend_end` | 入睡时间、工作日起床、周末起床 |
| `night.mute_buffer_sec` | 晚安后多久静音、早安前多久解除静音 |
| `night.disturb_mute_delay_sec` | 静音前被打扰时推迟多久再睡 |
| `night.disturb_cooldown_sec` / `disturb_max_per_night` | 小脾气冷却和每晚上限 |
| `schedule.horizon_days` | 提前展开的天数 |
| `schedule.reminder_resend_window_sec` | 提醒错过后的补发窗口 |
| `schedule.retention_days` / `log_retention_days` | 事件实例与日志清理天数 |
| `schedule.random_events_enabled` | 是否启用每日随机事件预案（默认 false；ambient 链独立于此开关） |
| `schedule.model_tools_enabled` / `model_daily_create_limit` | 模型日程工具开关与每日创建上限 |
| `wallpaper.enabled` | 壁纸池总开关；关闭后调试换背景和自动换背景都不可用 |
| `wallpaper.pool_size` / `static_count` / `dynamic_count` | 目标池大小与静态/动态数量，默认 `10/5/5` |
| `wallpaper.static_max_age_days` / `dynamic_max_age_days` | 静态/动态壁纸过期天数，默认 `3/5` |
| `wallpaper.bing_timeout_sec` | 必应壁纸接口超时秒数，默认 `8` |
| `wallpaper.refresh_delay_sec` | 发现需要更新后，刷新日程事件延迟秒数，默认 `300` |
| `wallpaper.llm_max_concurrent` | 同时生成的动态壁纸数量上限，默认 `2` |
| `memes.enabled` | 表情包总开关 |
| `memes.packs` | 启用哪些表情模块；如 `["maid"]`，`["*"]` 全部，`[]` 一个都不用 |
| `memes.chat_enabled` | 聊天时是否让模型选表情 |
| `memes.whisper_enabled` | 碎碎念是否随机配表情 |
| `memes.emotion_trigger_enabled` | 模型没选时是否按情绪关键词兜底配图 |
| `memes.emotion_trigger_chance` | 兜底概率，默认 `0.4` |
| `memes.cooldown_sec` | 兜底冷却秒数，默认 `15` |
| `memes.max_candidates` | 每次最多给模型看的候选数，默认 `30` |

### 头顶窗口 App

内置 DOM App 是 `schedule-notebook`（日程本）和 `wallpaper-lottery`（壁纸抽奖）。自定义 App 写在 `headwindow.apps`，`kind` 决定宿主怎么挂载，`source` 同时支持本地资源和网络链接：

```json
{
  "headwindow": {
    "enabled": true,
    "ttl_sec": 60,
    "auto_media": true,
    "apps": [
      {
        "id": "local-music",
        "title": "本地音乐",
        "kind": "media",
        "activity": "music",
        "source": "content/media/demo.mp3",
        "media_type": "audio",
        "weight": 1,
        "enabled": true,
        "visualizer": true
      },
      {
        "id": "demo-game",
        "title": "网页小游戏",
        "kind": "game",
        "activity": "game",
        "source": "https://example.com/game/",
        "width": 520,
        "height": 360,
        "weight": 1,
        "enabled": true
      }
    ]
  }
}
```

- `kind` 可以是 `iframe` / `media` / `dom`；`music`、`audio`、`video`、`web`、`link`、`url`、`page`、`html`、`game` 会按语义归一到这三类。
- `activity` 可选，决定桌宠在窗口打开时做的联动动作，可填 `game` / `music` / `video` / `focus` / `enjoy`；不填时按 `kind`（`game`→game、`music`/`audio`→music、`video`→video）或媒体文件扩展名自动推断。普通 `iframe`/`web` 默认不触发，避免看网页时乱做动作；需要时显式写 `activity` 即可。音乐/视频如果是网页链接而不是直链媒体，`kind` 用 `web`/`iframe` 并显式写 `activity`；代码不会硬编码 B 站、YouTube 等站点，避免把任意链接误判成媒体。
- 联动动作由服务端在窗口命令生成时从 `backend/animations.py` 的 `ACTIVITY_ACTIONS` 里随机选一条（例如游戏：玩魔方/下五子棋/忙碌点按/思考/雀跃庆祝；音乐：哼歌/摇摆/宅舞/女仆舞；视频：思考/碎碎念/哼歌/摇摆/敲桌面），写进 `latest_window.animation`；浏览器只负责播放，窗口关闭或 TTL 到时立即收住，不会一直卡在动作里。`focus` / `enjoy` 可给任意网页窗口显式指定。
- `source`：`https://...`、`//cdn...`、`/...` 直接使用；`assets/...`、`content/...`、`web/...` 或项目内 Windows 绝对路径会映射到 `/api/headwindow/local/...`。
- 自定义 `iframe` 不设 sandbox、不限制 URL；媒体默认尝试自动播放，被浏览器拦截时显示降级链接；`width/height` 会按视口短边的约 80% 缩放，优先放在桌宠头顶，头顶放不下时优先侧边，最后才退到下方，横竖屏切换会自动重算。
- 本机资源只开放 `assets/`、`content/`、`web/` 三个目录给 `/api/headwindow/local/`，不会暴露 `.env`、数据库等文件。
- 仓库内置一个启用的复古游戏 `retro-pong`（`web/games/retro-pong/index.html`）：双 AI 自动对打，点底部按钮可切手动；`config.json` 里 `web.example`、`media.local.example`、`video.local.example` 是默认关闭的示例。
- 默认还启用了两个可直接试的示例：`demo-music`（`content/media/retro-theme.wav`，8 秒芯片音乐）和 `demo-video`（`content/media/retro-pong-demo.webm`，6 秒乒乓录像）。
- 把本地音乐/视频直接放进 `content/media/` 就会自动发现，并加入调试下拉框和随机池；无需逐条写配置。`headwindow.auto_media` 默认 `true`，设为 `false` 可关闭自动发现。
- 也可以在 `headwindow.apps` 显式配置某个文件（自定义标题、尺寸、权重、开关）；显式配置优先于自动发现，同一个文件不会重复出现。
- 支持自动发现的扩展名：音乐 `.mp3/.m4a/.aac/.ogg/.oga/.opus/.wav/.flac`，视频 `.mp4/.webm/.ogv/.mov/.m4v`。子目录也会扫描。
- 调试面板的“打开头顶窗口”下拉框有“🎲 随机已启用窗口”，会按 `weight` 从已启用的自定义 App 里随机选一个游戏/视频/音乐；也可以直接指定某个 App。另有独立的“随机播放音乐”“随机播放视频”按钮，只从对应 `kind` 的已启用 App 里抽。
- 调试面板使用正文无衬线字体，并按“日程与动作 / 音乐与视频 / 壁纸 / 头顶窗口”分组；底部快捷按钮也改为正文字体，人物自己的日程本/抽奖弹窗保持原来的装饰字体不变。
- 换背景抽奖卡片在头顶窗口里使用自适应宽度，窗口位置由宿主统一计算，不再叠加独立弹窗的 `left/top`；动态壁纸预览 iframe 禁用滚动条，只显示缩略画面。
- 音乐 App 现在默认用频谱窗口渲染（`visualizer: true`），隐藏 `<audio>` 和播放控件，只显示镜像 LED 频谱；需要普通播放器时把该 App 的 `visualizer` 设为 `false`。视频仍走普通播放器。
- 频谱用本地打包的 `audioMotion-analyzer 4.5.4`，位于 `web/vendor/audioMotion-analyzer/`；频谱页面 `web/music-visualizer/` 和这个库是 **AGPL-3.0-or-later**，许可全文在该目录的 `LICENSE`，本项目其余自有代码继续使用 MIT。
- 频谱没有播放进度条；浏览器自动播放被拦截时会在频谱中央显示一个极小的“点击播放”按钮。远程音频需要目标站点允许 CORS，否则会自动降级为普通播放器。
- 想让游戏/视频/音乐经常出现，提高 `pet.headwindow_chance`（默认 `0.10`）；想临时只手动触发，就把 App 的 `weight` 设为 `0`，调试仍能指定打开，但 ambient 不会随机到它。
- 浏览器会拦截“带声音的自动播放”：视频会先尝试有声播放，失败后自动降级为静音播放；音乐如果被拦截，会显示频谱上的“点击播放”按钮。

## 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 健康检查、模型/语音/语音识别/素材格式 |
| GET | `/api/bootstrap` | 首屏配置、最近聊天、清空序号 |
| GET | `/api/animations` | 动画清单、动作池、点击音效 |
| GET | `/api/memes` | 启用模块、完整图片库、模块元数据、图片 URL、情绪标签和开关 |
| GET | `/api/state?client_id=&visible=1&ready=1` | 共享气泡、busy、下次碎碎念、聊天数、`latest_window`；同时上报客户端可见/就绪状态 |
| GET | `/api/schedule?start=YYYY-MM-DD&end=YYYY-MM-DD&include_ambient=false` | 只读日程范围查询，按天分组，包含内部事件；ambient 默认隐藏，不传日期则查今天 |
| POST | `/api/debug/events/request` | `{"kind":"browse|wallpaper|random_action|window|music|video|refresh_static","app_id":null,"delay_sec":5,"refresh_static":false}`；服务端写入 `origin=debug` 事件 |
| GET | `/api/headwindow/local/{path}` | 本机头顶窗口资源，仅限 `assets/`、`content/`、`web/` |
| GET | `/api/wallpapers` | 当前壁纸、图库、过期状态与是否需要更新 |
| POST | `/api/wallpapers/draw` | 兼容保留的手动抽奖接口；宠物自动/调试换背景已改由 `wallpaper.draw` 事件执行 |
| GET | `/api/wallpapers/{id}/image` | 静态壁纸图片 |
| GET | `/api/wallpapers/{id}/code` | 动态壁纸 HTML（已注入 CSP） |
| GET | `/api/messages?after_id=&limit=` | 增量聊天记录 |
| POST | `/api/chat` | `{"text":"...","client_id":"..."}` |
| POST | `/api/asr` | 原始 16 kHz 单声道 int16 PCM，返回 `{"text":"..."}`；前端已处理 webm/mp4/wav 解码 |
| POST | `/api/whisper` | 手动触发一次碎碎念；夜间按打扰处理 |
| POST | `/api/disturb` | `{"trigger":"click","client_id":"..."}` 夜间点击/拖拽/动作打扰 |
| GET | `/api/tts?text=&voice=` | Edge TTS 音频；全局静音时返回 423 |
| POST | `/api/clear` | 清空聊天记录 |
| GET | `/api/docs` | FastAPI 自带接口文档 |

## 目录

```text
dsh-pet-web/
  app.py                 FastAPI 入口、静态文件、启动横幅
  backend/
    config.py            config.json + .env
    prompts.py           人设、时间、动作/表情标记解析
    animations.py        动画池、动作分类
    memes.py             表情清单、情绪关键词筛选、随机选图
    db.py                SQLite 聊天记录 / 日程 / 发送记录 / 清空序号
    schedule.py          Planner + Dispatcher、ambient 链、夜间事件链、提醒、日程工具
    actions.py           ActionExecutor 与全部动作实现（唯一执行层）
    wallpapers.py        壁纸池、必应抓取、动态壁纸生成/校验/归档、幂等抽奖
    sentences.py         固定句池加载、按星期/时段加权选句
    llm.py               DeepSeek OpenAI 兼容客户端（支持原生工具调用）
    tts.py               Edge TTS 缓存、重试、备用音色
    asr.py               SenseVoice + sherpa-onnx 语音识别
    service.py           聊天锁、记忆、客户端 visible/ready、共享状态
  web/
    index.html
    style.css
    app.js               双 video 交叉淡入、拖拽、重力、聊天、TTS、麦克风
    manifest.webmanifest
  plan/
    night-mode-plan.md             夜间模式设计
    schedule-system-plan.md        日程系统设计
    unified-event-plan.md          统一事件、ambient、头顶窗口目标设计
  content/
    sentences.json      晚安/早安/打扰固定句池（非模型生成）
  models/
    sensevoice/         SenseVoice tokens + LICENSE；模型 ONNX（约 228 MB）不随 Git 提交
  assets/
    webm/                115 个 VP9 alpha 动画（Chrome/Firefox/安卓）
    mov/                 115 个 HEVC alpha 动画（iPhone/iPad/Safari）
    sound/ fonts/ logo.png
    memes/
      packs/
        maid/            27 张原版表情 + pack.json
        <模块名>/         其他模块（如本地模块）；用 memes.packs 启用
  data/
    pet.db               SQLite（自动创建）
    tts_cache/           TTS 缓存
    wallpapers/          壁纸池、当前/历史壁纸与归档（自动创建，不提交）
```

## 已知限制

- **没有鉴权和 HTTPS**：同一局域网内谁都能打开、聊天、清空记录。不要做端口映射到公网，等后续再加登录和 TLS。
- **手机 HTTP 不能直接开麦**：浏览器只在安全上下文（HTTPS 或 localhost）暴露 `getUserMedia`。手机访问 `http://192.168...` 时，页面会改用系统录音/文件选择上传；这是当前 HTTP 限制下的折中。想要手机网页内直接录音，需要后续加 HTTPS。
- 语音识别是“录一段再识别”，不是实时流式；默认最长 30 秒，CPU 识别，模型约 228 MB。
- **iPhone/iPad** 使用 `assets/mov` 的 HEVC alpha；Chrome/Firefox/安卓使用 `assets/webm`。Safari 只认 `.mov`，所以两份素材都保留。
- 同时开多个标签页时，自动朗读可能各念一遍；这是浏览器端行为，暂未做“只让一个标签页出声”的选举。
- 自动碎碎念只在有页面每 2 秒轮询时触发；关掉所有页面就不会自己说话。
- 头顶气泡只在聊天、碎碎念或手动触发时出现 15–20 秒，**不是常驻**；刷新页面不会重放上一句。这是为了和 dsh-pet 保持一致。
- 没有做设置面板；表情包靠编辑 `config.json` 的 `memes.packs` 选模块、编辑 `assets/memes/packs/<模块>/pack.json` 管理图片，日程/夜间时间也靠编辑配置；改完要重启。日程现在有只读查看器和小本本，但还没有手动编辑、取消或补发入口。
- 模型日程工具依赖原生 function calling；当前 DeepSeek 接入已支持，若换成不支持工具调用的 OpenAI 兼容服务，需要另行接受限 JSON 兜底。
- 表情包是静态图片；情绪关键词内置在 `backend/memes.py`，新情绪可以优先在该模块 `pack.json` 顶层的 `emotion_keywords` 里追加，不用改代码；改完清单要重启服务。

## 素材许可

代码参考 `dsh-pet`（MIT）。角色、动画、字体、音效等素材版权归原作者，**禁止商用**；公开二创须署名：
<https://github.com/PC2005-cloud/dsh-pet>

详见 [ASSETS-NOTICE.md](ASSETS-NOTICE.md)。
