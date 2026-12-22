# dsh-pet-web 交接说明（v0.5.0）

## 0. 一句话

这是一个已经跑通的局域网 Web 宠物服务：FastAPI + SQLite + 原生前端，把 `dsh-pet` 的 115 个透明动画和 27 张表情包搬进浏览器，接 DeepSeek 聊天、Edge TTS、SenseVoice 语音输入，手机/平板/电脑都能用。

## 1. 位置、运行方式、地址

- 工作目录：`C:\Users\uygm2\Project\Ai`
- 项目目录：`C:\Users\uygm2\Project\Ai\dsh-pet-web`
- Git 仓库：<https://github.com/EternityUY/dsh-pet-web>（public；主分支 `main`，当前开发分支 `feature/wallpaper-pool`，从 `feature/night-schedule-system` 的 `489a329` 分出）
- 仓库不提交 `.env`、`data/pet.db*`、`data/tts_cache/` 和 `models/sensevoice/model.int8.onnx`（约 228 MB）；新克隆要按 README 补模型
- Python：`C:\Users\uygm2\Anaconda3\python.exe`
- 监听：`0.0.0.0:8765`
- 本机：`http://127.0.0.1:8765/`
- 局域网：`http://192.168.101.12:8765/`（以启动横幅为准；不要用 `192.168.125.1` / `192.168.119.1` 这类虚拟网卡地址）
- 启动：双击 `start.bat`，或：
  ```powershell
  powershell -NoProfile -ExecutionPolicy Bypass -File .\start.ps1
  ```
- 服务可能已经在后台运行。**先 `GET /api/health` 检查**；如果 8765 已被占用，不要重复起第二个实例，先确认是不是它。
- 当前检查时服务正在运行（PID 23436，`python -u app.py`）；版本 `0.5.0`。
- Windows 防火墙已给 `Anaconda3\python.exe` 放行 Public 入站；不要随意改防火墙。

## 2. 技术栈与结构

- FastAPI + uvicorn + SQLite + 原生 HTML/CSS/JS
- **没有 Vue/React，没有 Node 构建步骤**；不要为了小改动引入框架
- 动画：115 个透明 webm（VP9 alpha）+ 115 个 mov（HEVC alpha）
  - Chrome/Firefox/安卓 → `assets/webm`
  - iPhone/iPad/Safari → `assets/mov`
  - 前端用两个 `<video>` 交叉淡入，不要换成 Live2D
- 关键文件：
  - `app.py`：FastAPI 入口、lifespan、所有 API、静态挂载、启动横幅
  - `backend/config.py`：`config.json` + `.env`
  - `backend/memes.py`：表情模块加载、启停、情绪关键词筛选、随机选图
  - `backend/service.py`：聊天锁、记忆、客户端 visible/ready、多端共享状态、表情触发、日程接入
  - `backend/schedule.py`：日程 Planner/Dispatcher、ambient 链、夜间事件链、提醒补发、模型日程工具、`latest_window`
  - `backend/actions.py`：`ActionExecutor` 与全部动作实现（唯一执行层）
  - `backend/wallpapers.py`：壁纸池、必应抓取（`idx=0/8` 两页）、模型动态壁纸生成与校验、归档、幂等抽奖
  - `backend/sentences.py`：固定句池加载与按星期/时段选句
  - `backend/llm.py`：DeepSeek OpenAI 兼容客户端（支持原生工具调用）
  - `backend/tts.py`：Edge TTS 缓存、重试、备用音色
  - `backend/asr.py`：SenseVoice + sherpa-onnx
  - `backend/db.py`：SQLite，消息（含 `meme` 列）、`chat_clear_seq`、日程定义/实例/日志、发送记录、句子使用计数
  - `web/index.html` / `web/style.css` / `web/app.js`：双 video、气泡/聊天表情、灯箱
  - `models/sensevoice/`：`tokens.txt` + `LICENSE`；`model.int8.onnx`（约 228 MB）不随 Git 提交
  - `assets/`：约 206 MB，动画/音效/字体/logo；`assets/memes/packs/` 下按模块放表情和 `pack.json`
  - `data/pet.db`：聊天记录与日程/发送记录；`data/tts_cache/`：TTS 缓存；`data/wallpapers/`：壁纸池/归档（自动创建，已在 `.gitignore`）
- 前端静态资源查询串当前是 `?v=0.5.1.9`（统一事件、ambient 链、HeadWindowHost、调试随机窗口、内置复古乒乓、音乐/视频调试、音乐频谱、调试面板/头顶窗口响应式、调试去本机限制、换背景头顶窗口修复、表情气泡不再翻到脚下，以及头顶窗口专注/享受联动动作这版临时 bump，未改应用版本号）。改 `app.js`/`style.css` 后记得同步 bump，否则浏览器可能吃缓存。

## 3. 已实现功能

- 115 个动画：待机呼吸、点击反应、拖拽悬空、落地碰撞、随机小动作、思考、碎碎念
- 点击、拖拽、抛起、重力、弹跳、碰撞反馈
- DeepSeek `deepseek-flash` 聊天；SQLite 持久记忆，默认 10 轮
- 动作标记驱动动画；聊天回复可触发动作
- 手动碎碎念 + 自动碎碎念（默认 300 秒，由服务端 ambient 链触发）
- Edge TTS 中文语音；失败自动退回浏览器 `speechSynthesis`
- 多设备同步：一台发消息，其他设备同步气泡和聊天记录
- 清空聊天记录会通过 `chat_clear_seq` 同步到其他设备
- 手机/平板响应式布局、PWA manifest、图标
- **表情包（v0.4.0，模块化）**：
  - 模块目录：`assets/memes/packs/<模块>/`，每个模块有 `pack.json` 和图片；仓库自带 `maid`（27 张原版），本地另有 `murasame`（11 张，已由 `.git/info/exclude` 排除，不提交）
  - `config.json` 的 `memes.packs` 控制启用哪些模块：`["maid"]` / `["murasame"]` / `["maid","murasame"]` / `["*"]` / `[]`；改完重启。当前配置是 `["maid","murasame"]` 混用，`max_candidates=40`，两包 38 张都会进候选
  - 加载器：`MemePool` 只把启用模块的条目注入聊天/碎碎念/情绪兜底；`GET /api/memes` 同时返回 `memes`（启用）、`library`（全部图片，前端渲染旧消息）、`packs`（模块元数据）
  - 清单条目字段仍为 `name/file/desc/emotions/weight`；模块顶层 `emotion_keywords` 可追加新情绪关键词（示例预置了「害羞」），只有模块启用时生效；内置词在 `backend/memes.py` 的 `EMOTION_KEYWORDS`
  - 聊天：`service.chat` 只把当前候选（最多 `max_candidates` 张）附在 prompt 后面；模型用回复末尾 `[图:名称]` 选图，`prompts.extract_chat_meme` 剥离并校验名称，取不到合法名称就不配图
  - 历史回放：assistant 的 `[图:名称]` 会写回历史供模型参考；已禁用模块的旧图不再注入 prompt，但前端仍能显示
  - 情绪兜底：模型没选时，`_maybe_auto_meme` 用当前启用模块的关键词命中 + 概率/冷却补图，不额外调模型
  - 碎碎念：从当前启用模块随机挑一张，把图片 `desc` 注入 prompt，再存 `meme`
  - DB：`messages.meme TEXT`，启动时用 `PRAGMA table_info` 检测后 `ALTER TABLE`，幂等迁移旧库
  - 前端：`GET /api/memes` → `state.memeIndex`（取 `library`）；头顶气泡 `.bubble-meme`、聊天 `.msg-meme`、灯箱 `#memeViewer`
  - 开关在 `config.json` 的 `memes` 段，可独立关闭聊天/碎碎念/情绪兜底，并调概率、冷却、候选数
- **夜间模式与日程（v0.5.0）**：
  - 新表 `event_definitions` / `event_occurrences` / `event_logs` / `send_records` / `sentence_usage`；所有建表/索引用 `IF NOT EXISTS`，旧库可原地升级。
  - `backend/schedule.py` 是唯一状态翻转入口：`night.enter` / `mute.start` / `mute.end` / `night.exit` 事件驱动夜间、全局静音和睡觉标志；`reconcile_state` 只生成补齐事件，不直接改状态。
  - 夜间事件链按 `config.night` 展开到未来多天；周末起床用 `weekend_end`，跨午夜按入睡日/起床日分别取日期。
  - 固定句池 `content/sentences.json`，晚安/早安按星期和 `time_band` 过滤，每句可配表情；发送记录有 `(event_type, event_date)` 唯一约束，问候不会重复。
  - 夜间打扰：点击/拖拽/聊天/语音输入/手动碎碎念/动作按钮不调 LLM，写 `chat` 消息 + 小脾气表情；冷却 50 秒、每晚最多 30 条、安全关键词改温和句。`mute.start` 前被打扰会取消并重排到 `now+600s`，若超过 `mute.end` 则当晚不再静音。
  - 全局静音独立于用户 `soundEnabled`；服务端 `/api/tts` 返回 423，前端所有声音入口（含手动 `force`）都拦截，声音按钮显示“夜间静音中”。
  - 提醒错过 grace 后在 6 小时窗口内生成补发实例；问候超时不补发。日程维护每 03:30 清理旧实例/日志。
  - 模型日程工具：`schedule_get_context` / `list_events` / `create_event` / `update_event` / `cancel_event`，只允许 `reminder` / `message.fixed`，需结束条件，保护系统事件，每日创建上限 10。重复事件按“下一个发生时段”起算，当天时间已过时不会立刻补发；原生 function calling 与后端校验字段见 `backend/schedule.py`。
  - **统一事件 / ambient / 头顶窗口（v0.5.1）**：自主、定时、调试动作都先写 `event_occurrences`，再由唯一 Dispatcher 调用 `ActionExecutor`；前端旧随机动作定时器和调试 5 秒 `setTimeout` 已删除。`event_occurrences.origin` 取值 `schedule/ambient/debug/model/user`，迁移旧库会补列；部分唯一索引保证全局最多一条 pending ambient。
  - ambient 链在 `ScheduleEngine` 内按 `pet.random_action_min_sec/max_sec` 从上一条终态续排；夜间、静音、没有可见且 ready 客户端时暂停。客户端在 `/api/state` 上报 `visible` / `ready`，`ready` 由宿主一处计算（页面可见、桌宠空闲、未拖动/聊天/日程查看器/头顶窗口/换背景）。ambient 动作权重为 `schedule_browse_chance`、`wallpaper_change_chance`、`headwindow_chance`，剩余概率随机动作。
  - `latest_window` 只保留最新值，不 ack、不重放；客户端首次拿到状态记下当前 id，后续只有 id 变化、未过 TTL、本页可见且 ready 才开窗，忙碌/隐藏/夜间直接跳过。内置 DOM App：`schedule-notebook`、`wallpaper-lottery`；自定义 App 在 `headwindow.apps`，支持 `iframe` / `media` / `dom`，`source` 可为本机 `assets/content/web` 相对路径或任意 URL，由 `/api/headwindow/local/...` 或直链加载，iframe 不设 sandbox。仓库内置已启用的 `retro-pong`（`web/games/retro-pong/index.html`），双 AI 自动对打、点击切手动；默认还启用了 `demo-music`（`content/media/retro-theme.wav`）和 `demo-video`（`content/media/retro-pong-demo.webm`）作为可直接调试的示例；`headwindow.auto_media=true` 时还会自动发现 `content/media/`（含子目录）里的音频/视频并加入调试下拉框与随机池，显式配置同一文件时显式条目优先；`content/media/README.md` 有说明。
  - **头顶窗口尺寸/位置**：按视口短边（`min(innerWidth, innerHeight)`）的约 80% 限制宽高，优先放在宠物头顶；头顶空间不足时优先侧边，最后才退到下方；窗口尺寸和位置在 resize/横竖屏切换时自动重算。
  - **头顶活动联动动作**：`HeadWindowAppConfig.activity` 可选 `game/music/video/focus/enjoy`，不填时从 `kind` 和媒体扩展名推断；`backend/animations.py` 的 `ACTIVITY_ACTIONS` 定义专注/享受动作池。`window.open` 执行时由服务端随机选一条写进 `latest_window.animation`，客户端在窗口 mount 成功后播放一次；窗口关闭时如果当前动作来源是 `window` 会立即 `playIdle()`，避免动作继续做或挡住下一次窗口。普通 `iframe/web` 不填 `activity` 默认不触发；网页形式的音乐/视频链接（非直链媒体）需显式写 `activity`，不按站点域名硬编码判断。新增动作池用到 `工作状态-忙碌点按`、`工作状态-清点归档`、`工作状态-雀跃庆祝`、`开心小跑` 等原本没进随机池的素材，并纳入启动素材校验和前端 `allNames`。
  - **表情/文字气泡**：气泡永远在人物上方；空间不足时用 `--bubble-shift` 向下压进人物头顶区域（最多到人物底部），不再使用旧的 `is-below` 翻到脚下。表情图最大高度限制为 `min(30dvh, 240px)`，横屏也会跟着收缩。
  - **日程查看器与桌宠小本本**：`GET /api/schedule?start=&end=&include_ambient=` 只读查询 `event_occurrences`，按天返回，ambient 默认隐藏；`📒 日程` 按钮弹窗按昨日/今天/明天/后天切换。自动翻本本改为服务端 ambient 选中 `system.window_open` 后由头顶宿主打开，悬停/按住暂停、翻完自动收起；日程为空不开。
  - **音乐频谱**：`kind=media` 且 `media_type=audio` 的 App 默认 `visualizer: true`，前端不再直接挂 `<audio controls>`，而是用 `web/music-visualizer/index.html` 的 iframe 加载本地打包的 `audioMotion-analyzer 4.5.4`，隐藏音频、只画频谱；`visualizer: false` 可恢复普通播放器。频谱页支持本地文件和同源/CORS 远程文件；远程无 CORS 会自动降级为普通播放器；自动播放被拦截时显示“点击播放”。audioMotion 和频谱页面是 AGPL-3.0-or-later，许可和说明在 `web/vendor/audioMotion-analyzer/`。
  - **调试面板**：`🧪 调试` 只 POST `/api/debug/events/request`，由服务端写 `origin=debug`、`scheduled_at=now+delay` 的 occurrence；不再限制本机访问，也不使用远程 token，局域网内能访问到服务的客户端都可调用（需要关闭时把 `debug.enabled` 设为 `false`）。支持 `browse/wallpaper/random_action/window/music/video/refresh_static`，有 pending 数和每分钟频率上限；`window` 不传 `app_id` 时按 `weight` 从已启用自定义 App 随机选游戏/视频/音乐；`music` / `video` 只从对应 `media_type` 的 App 中随机选。面板按“日程与动作/音乐与视频/壁纸/头顶窗口”分组，使用正文字体而不是装饰字体，底部快捷按钮也改为正文字体。
  - **壁纸池与头顶抽奖**：`backend/wallpapers.py` 维护 `data/wallpapers/pool.json`，目标 5 静态（必应，3 天过期）+ 5 动态（含永久内置 `builtin.ocean`，模型生成的自包含 HTML/CSS/JS/Canvas，5 天过期）。旧静态/旧动态都归档到 `data/wallpapers/archive/`，不删除；文件名和目录只用 ASCII。动态 HTML 经过禁用外链/网络/存储/跳转的校验，并注入 CSP，前端放在 `sandbox="allow-scripts"` 的 iframe 中。
  - 必应抓取同时请求 `HPImageArchive.aspx` 的 `idx=0` 和 `idx=8` 两页，默认超时 8 秒；失败/不足时用模型生成的动态壁纸补位。模型并发生成上限 `wallpaper.llm_max_concurrent=2`。
  - 自动/调试换背景统一走 `wallpaper.draw` 事件：服务端按 occurrence key 做幂等抽奖，只抽一次，把 `selected + items` 放进窗口命令；客户端抽奖动画结束前不应用其他来源的 `wallpaper.current`，动画结束后应用同一结果。若发现过期或池子不满会写入 `system.wallpaper_refresh` 事件，延迟 `wallpaper.refresh_delay_sec=300` 秒异步更新。
  - 换壁纸成功后，抽奖卡片收起，桌宠播放“点击回应-开心跃动”（回退顺序：挠痒咯咯笑、元气挥手）；正在聊天、拖拽或睡觉时不打断当前状态。
- **SenseVoice 语音输入**：
  - 电脑 `127.0.0.1`：直接 `getUserMedia` + MediaRecorder，录音结束自动识别并发送
  - 手机 HTTP：浏览器不允许直接开麦，点麦克风会走系统录音/文件选择，上传后识别并发送
  - 录音最长 30 秒；浏览器解码/重采样为 16 kHz 单声道 PCM16，再 POST `/api/asr`
  - 录音只在内存识别，不落盘

## 4. 语音输入的关键坑（重点）

**不是网页没有麦克风，而是浏览器只在安全上下文暴露 `navigator.mediaDevices.getUserMedia`：**

- `http://127.0.0.1` / `localhost` / HTTPS → 可以
- `http://192.168.101.12` 这类局域网 HTTP → `navigator.mediaDevices` 是 `undefined`
- 之前 OLVtuber 数字人如果是在 localhost 打开的，所以麦克风正常；同一套代码换到局域网 IP 也会被浏览器拦

所以当前实现是两条路：

1. 安全上下文（电脑 localhost）：网页内直接录音
2. 非安全上下文（手机 HTTP）：用 `<input type="file" accept="audio/*" capture>` 调系统录音/文件选择，再把音频读进来解码上传

**不要在没有 HTTPS 的情况下承诺“手机网页点一下就直接说话”。** 真要手机网页内直接开麦，下一步是 HTTPS（自签/内网 CA/mkcert 等），并注意 iOS 对证书信任的要求。

## 5. 配置与密钥

`config.json`：

- `pet.name` / `pet.persona`：当前默认是 dsh-pet 的“蓝毛小女仆”；用户最初想要“小千”，README 有切换示例，**不要擅自改人设**
- `llm.model`：`deepseek-flash`；**不要用 `deepseek-pro`**
- `voice.name`：`zh-CN-XiaoyiNeural`，备用 `zh-CN-XiaoxiaoNeural`
- `asr.enabled`：语音输入开关
- `asr.model_path` / `asr.tokens_path`：默认 `models/sensevoice/...`
- `asr.max_seconds`：默认 30
- `pet.whisper_interval_sec`：默认 300
- `pet.schedule_browse_chance`：ambient 选择“翻日程”的概率，默认 0.18；`0` 关闭自动翻本本，手动查看器不受影响
- `pet.wallpaper_change_chance`：ambient 选择“换背景”的概率，默认 0.10；`0` 关闭自动换背景，调试仍可用
- `pet.headwindow_chance`：ambient 选择“打开头顶窗口”的概率，默认 0.10
- `ambient`：`ambient_max_delay_sec` / `ambient_guard_sec` / `window_min_gap_sec`；`headwindow.enabled/ttl_sec/auto_media/apps`（音乐 App 可设 `visualizer: false` 恢复普通播放器）；`debug.enabled/max_pending/max_requests_per_minute`
- `wallpaper.enabled` / `pool_size` / `static_count` / `dynamic_count`：壁纸池开关与目标数量（默认 `true` / `10` / `5` / `5`）
- `wallpaper.static_max_age_days` / `dynamic_max_age_days`：静态 3 天、动态 5 天过期归档
- `wallpaper.bing_timeout_sec` / `refresh_delay_sec` / `llm_max_concurrent`：必应超时 8 秒、异步刷新延迟 300 秒、模型并发 2
- `memes.enabled`：表情包总开关
- `memes.packs`：启用哪些表情模块；当前为 `["maid","murasame"]`（仓库示例/默认是 `["maid"]`），`["*"]` 全部，`[]` 一个都不用
- `memes.chat_enabled` / `memes.whisper_enabled` / `memes.emotion_trigger_enabled`：聊天选图、碎碎念配图、情绪兜底，互相独立
- `memes.emotion_trigger_chance`：默认 0.4；`memes.cooldown_sec`：默认 15；`memes.max_candidates`：默认 30，当前混用两包 38 张时调成 40

`.env`：

- 有 `DEEPSEEK_API_KEY`，不要读取/打印/提交/通过 `/static` 暴露
- `/static` 只挂载 `web/`，`/assets` 只挂载 `assets/`；不要把项目根目录挂成静态
- 如果 Key 缺失，不要硬编码，问用户

依赖：

- `edge-tts` **必须 >= 7.4.2**；旧版会因微软 `Sec-MS-GEC` 校验返回 403
- `sherpa-onnx` 2.0.4 已装在 Anaconda
- `numpy` 已装
- `requirements.txt` 已包含这些

## 6. 已验证 / 测试方式

已做过：

- `/api/health`、`/api/bootstrap`、`/api/animations`、`/api/state`、`/api/messages`、`/api/tts`、`/api/asr` 200
- DeepSeek 真实聊天、动作标记、SQLite 记录
- 自动碎碎念调度（临时 DB 测试）
- 表情包模块测试：maid 27 张 / murasame 11 张 / 双模块 38 张，`memes.packs` 启停、模块关键词合并、`library` 图片 URL、历史回放过滤；情绪候选筛选、`[图:名称]` 解析/未知名称剔除、旧库加列迁移；假 LLM 验证聊天显式选图、情绪兜底、碎碎念配图
- 模块化后重启验证：默认 `["maid"]` 时 health 27、library 38；随后按用户要求切到 `["maid","murasame"]` 并重启，当前 health 38、`active_packs=["maid","murasame"]`、`max_candidates=40`，38 张全进候选；maid/murasame 图片 URL 均 200；Headless Edge 此前加载无 console error
- 真实 DeepSeek 聊天 `我今天好累啊，压力好大，呜呜` → 返回 `[图:压力一只大肥鱼]`，存储和界面显示正确
- 桌面/手机尺寸 Playwright：启动、待机视频、点击、拖拽、聊天、气泡，无 console error
- 表情 UI 回归：真实碎碎念带图，头顶气泡图片可加载且不超出视口；聊天消息图片可加载；点击打开灯箱、Esc 关闭；测试聊天已清空
- 双客户端同步：聊天气泡、手动碎碎念、清空记录
- 语音输入两条路径：
  - localhost + Chrome 假麦克风 → 录音 → `/api/asr` → 自动发送
  - LAN HTTP + filechooser 选择 WAV → `/api/asr` → 自动发送
- `mov` 在 Chrome iPhone 模拟中能加载；**没有在真实 iPhone Safari 上实测**，如果用户反馈 iPhone 问题，需实机验证 HEVC alpha
- v0.5.0 夜间/日程（前端 `?v=0.5.0.5`）：`python -m unittest discover -s tests -v` 10 项通过（临时 SQLite）；本轮已启动 8765，并用 Headless Chrome 验证：`📒 日程` 四个日期页签、昨日/今天/明天/后天切换、Esc 关闭、无 console error；用临时把旧定时器调到 3 秒、翻日程概率调到 1.0 的方式验证小本本自动打开、先今天再明天、自动滚动、悬停暂停/移开恢复、手机视口下手指按住暂停/抬起恢复且不拖拽桌宠、思考动画循环、翻完自动关闭。另用真实配置验证 `🧪 调试` 面板：动作列表、Esc/点击遮罩关闭、`自己翻看日程本` 点击后约 5 秒触发、`自己做个随机动作` 点击后约 5 秒触发随机动作，均无 console error；手机视口下调试弹窗无溢出。针对小本本位置和裁切，额外在 1280×900、1280×720、1366×768、390×844、844×390 下检查：`is-below` 已移除，小本本始终在宠物上方；尺寸固定为 340 宽、216–240 高（横屏 844×390 为 120 高），全部完整落在视口内；844×390 会允许盖住顶栏而不被裁切。测试后配置已恢复 `25/70/0.18`。**尚未做真实时间夜间链在浏览器端的完整切换实测**。
- 壁纸池（前端 `?v=0.5.0.7`）：`pytest -q` 17 项通过；用真实必应和 DeepSeek 生成 5 静态 + 5 动态（4 个模型场景 + `builtin.ocean`）。Headless Chrome 1280×900 验证：调试勾选“触发更新壁纸”后 5 秒出现头顶 10 格抽奖卡片，卡片底边在宠物顶边上方约 8px，抽中动态后 `wallpaperFrame.srcdoc` 约 7.6KB 且正常播放，无 console/page error；同时确认静态图库被同步替换、没有安排 `wallpaper.refresh` 事件。390×844 手机视口下卡片完整落在视口内、同样在上方约 8px、10 格、无横向溢出。另用初始化注入 `Math.random=0` 把旧定时器固定到 25 秒、再改成 `0.25` 命中换背景区间的办法，验证旧定时器能直接触发抽奖（本轮选中一张必应静态图）。换壁纸成功后确认 `videoA`/`videoB` 切到 `点击回应-开心跃动.webm` 且正在播放，抽奖卡片已收起。
- 统一事件（前端 `?v=0.5.1.6`）：`pytest -q` 36 项通过，`node --check web/app.js`（按 ES module 检查）、`python -m compileall` 通过。新增测试覆盖 old DB origin 迁移与 pending ambient 唯一索引、ambient ready 门控/执行时掉 ready、夜间跳过、终态接续、重启恢复、空位查找、request key 幂等、debug 绕过 ready/要求 active、debug 随机窗口、ambient 默认隐藏、壁纸 draw key 幂等；内置 `retro-pong` 用 Node 桩跑过 600 秒自动对打，比分正常推进；用 Playwright + 系统 Edge 无头浏览器验证了页面中文、桌宠待机视频加载、调试随机窗口打开 `retro-pong`、调试音乐/视频按钮能打开 `demo-music`/`demo-video`，也能自动发现并播放 `content/media/` 里的本地 mp3/mp4，无 page error/console warning。
- 音乐频谱（前端 `?v=0.5.1.6`）：`pytest -q` 36 项通过，`node --check web/app.js` 和内联频谱模块脚本检查通过。用 Playwright + 系统 Edge 验证：调试音乐按钮会打开 `music-visualizer` iframe（本地或自动发现的 mp3），`audio` 正在播放、canvas 约为 298×120、页面高度 120、无 page error/console warning；直接打开频谱页无手势时显示“点击播放”，点击后正常播放；跨域无 CORS 的远程音源会自动降级为普通播放器并显示说明。频谱页加载 `audioMotion-analyzer 4.5.4`，本地许可在 `web/vendor/audioMotion-analyzer/LICENSE`（AGPL-3.0-or-later）。
- 调试面板/头顶窗口响应式（前端 `?v=0.5.1.6`）：`pytest -q` 36 项通过，`node --check web/app.js` 通过。调试面板改用正文字体，按“日程与动作/音乐与视频/壁纸/头顶窗口”分组，7 个调试按钮逐个验证仍 POST 正确的 `kind`，并自动关闭面板；底部快捷按钮也改用正文字体。头顶窗口按 `min(窗口宽, 窗口高)` 的 80% 限制宽高：390×844 手机上 `retro-pong` 从 400×290 缩到 312×235 并位于宠物头顶上方约 10px，视频同为 312×235，音乐频谱 300×160，日程本 312×279 且列表可滚动；844×390 横屏手机放不下头顶时改为侧边 262×204，不再掉到脚下；横屏切换时位置自动重算；1024×768 平板仍保持 400×290 在头顶，无 page error/console warning。
- 调试远程/换背景窗口修复（前端 `?v=0.5.1.7`）：`pytest -q` 36 项通过，`node --check web/app.js`、`compileall` 通过。移除 `/api/debug/events/request` 的本机判断以及 `debug.allow_remote`/`debug.token` 配置；通过本机局域网 IP 调用该接口返回 `ok: true`，从局域网地址打开页面后调试面板和“换背景”按钮也能正常触发。修复 `wallpaper-lottery` 头顶窗口：不再把独立抽奖卡片的 `left/top` 写进窗口，宿主 `scrollWidth==clientWidth`、`scrollHeight==clientHeight`；桌面 1280×800、手机 390×844/844×390 下抽奖卡片和 10 格都位于窗口内，动态壁纸预览 iframe 加 `scrolling="no"` 且仍能渲染 canvas；无 page error/console warning。
- 表情气泡位置修复（前端 `?v=0.5.1.8`）：`pytest -q` 36 项通过，`node --check web/app.js` 通过。用 Playwright + 系统 Edge 在 375×667 短屏手机触发碎碎念表情气泡，修复前气泡带 `is-below` 且落在人物脚下、部分被舞台裁掉；修复后 375×667、390×844、844×390 及 1280×800 均不再出现 `is-below`，气泡保持在人物上方/允许覆盖人物，横屏也落在舞台内；无 page error/console warning。
- 头顶活动联动动作（前端 `?v=0.5.1.9`）：`pytest -q` 39 项通过，`node --check web/app.js` 通过。新增测试覆盖 `activity` 从 `kind`/`media_type` 推断、`window.open` 为 game/music/video 选动作、日程本窗口不带动画。用 Playwright + 系统 Edge 读取 `/api/state` 的 `latest_window.animation` 后分别打开 `retro-pong`/`demo-music`/`demo-video`，桌宠 active video 实测为 `工作状态-思考冒泡`/`优雅女仆舞`/`轻快摇摆舞`，与服务端下发一致；每个窗口关闭后都立刻回到 `待机呼吸休闲`，无 page error/console warning。验证时先等约 20 秒让页面加载触发的 ambient 动作结束；若桌宠正忙，窗口命令仍会按原有 `isPetReady()` 语义被跳过。

真实机器上已第一次跑过壁纸事件启动逻辑，但异步 300 秒事件本身的完整等待仍需真实时间验证。

测试注意：

- 测试产生的聊天记录要清掉，但当前 DB 已有用户/历史对话和碎碎念，**不要整体清空**；清理前先确认并备份，避免误删用户数据
- 临时 Playwright 脚本和截图不要留在项目根目录
- 真实 DeepSeek 请求会消耗额度，别反复狂测
- 测试 ASR 可用：
  `C:\Users\uygm2\Project\Ai\Open-LLM-VTuber\models\sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17\test_wavs\zh.wav`

## 7. 已知限制 / 不要做

- **没有鉴权、没有 HTTPS**：用户明确说先不做。只适合局域网，不要做公网端口映射。
- 手机 HTTP 不能直接开麦；当前是系统录音/文件上传的折中。
- ASR 是“录一段再识别”，不是实时流式/VAD 打断；30 秒上限，CPU 识别。
- 多标签页同时打开时，自动朗读可能各念一遍；暂未做“只让一个标签页出声”的选举。
- 自动碎碎念依赖至少一个页面在轮询；所有页面关闭就不会自己说话。
- 没有设置面板；表情包靠编辑 `config.json` 的 `memes.packs` 选模块、编辑 `assets/memes/packs/<模块>/pack.json` 管理图片，改完要重启。日程已有只读查看器和小本本，但还没有手动编辑/取消/补发入口；余额/睡觉等 dsh-pet 扩展也还没有。壁纸池有自动刷新和调试换背景，但还没有单独的管理面板。
- 头顶气泡只在聊天/碎碎念/手动触发时出现 15–20 秒，不是常驻；刷新页面不会重放上一句（与 dsh-pet 首拉不重放的约定一致）。
- 素材来自 dsh-pet：**禁止商用**，公开二创须署名；SenseVoice 模型遵循上游 FunASR/SenseVoice 许可。详见 `ASSETS-NOTICE.md`。
- 不要删除 `assets/`、`models/`、`data/pet.db`，除非用户明确要求。

## 8. 已经踩过的坑

- `edge-tts` 7.2.8 → 403；升级 7.4.2 解决
- `deepseek-flash` 给很小的 `max_tokens` 会返回空内容；不要设很小的上限，当前不传 `max_tokens`
- `service.chat` 的 `busy` 必须在 `finally` 重置，否则第一次聊天后永久“思考中”
- FastAPI 路由返回 `JSONResponse | dict` 时要加 `response_model=None`
- `start.ps1` 里环境变量要写 `$env:LOCALAPPDATA`，不是 `$LOCALAPPDATA`
- PowerShell 写 JSON 容易带 BOM；用 Python 或 `[IO.File]::WriteAllText` 写无 BOM UTF-8
- 手机 HTTP 下 `navigator.mediaDevices` 为 `undefined`，不要用“网页没写麦克风”解释
- 静态挂载不要把 `.env` 暴露出去
- 模型有可能写出不存在或不在清单里的 `[图:名称]`；服务端必须剥掉标记并按清单校验，不能直接使用模型给的名称拼路径
- 表情包很多时不要把所有描述都塞进 prompt；当前只给 `max_candidates` 张（默认 30），其余靠情绪词筛选
- SQLite 旧库没有 `meme` 列；迁移必须用 `PRAGMA table_info` 判断后再 `ALTER TABLE`，不能假设全新库

## 9. 可选的下一步

用户还没指定下一步，以下只是候选，**只做用户明确指定的**：

1. 加 HTTPS（自签/内网 CA/mkcert），让手机网页内直接开麦
2. 把人设切换成“小千”（改 `config.json`，不是改代码）
3. ASR 改成流式/VAD，或加“识别后先填输入框、不自动发送”的开关
4. 加登录/鉴权
5. 设置面板、表情包管理/批量导入、余额/睡觉等扩展
6. 真实 iPhone/iPad 实机测试 `.mov` 和麦克风
7. UI/性能/手机端细节打磨

## 10. 交接工作方式

1. 先读 `README.md`、`config.json`、`app.py`、`backend/asr.py`、`web/index.html`、`web/app.js` 的相关段落。
2. 先复述你理解的现状和计划，再动手；不要大改/重写已有架构。
3. 改前端记得 bump `?v=`；改配置/版本记得同步 `config.json`、`backend/__init__.py`、`app.py` 的版本信息。
4. 改完先跑 `/api/health`，再做浏览器回归；测试完清聊天记录、删临时脚本。
5. 不要打印 `.env`、API Key；不要把 Key 写进日志/前端。
6. 用户是中文用户，默认用中文回答。
