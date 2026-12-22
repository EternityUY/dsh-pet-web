# dsh-pet-web 当前架构（v0.5.0）

> 本文是 v0.5.0 时期的历史架构说明。统一事件、服务端 ambient 链、`HeadWindowHost` 与调试事件入口已在 v0.5.1 落地，当前结构见 [README.md](../README.md) 与 [HANDOFF.md](../HANDOFF.md)。
>
> 当前分支：`feature/wallpaper-pool`
> 服务入口：`http://127.0.0.1:8765/`
> 进程模型：单进程 FastAPI + uvicorn

![dsh-pet-web 当前架构分层](architecture-v0.5.0.png)

## 1. 五层结构

| 层 | 主要职责 | 代码入口 |
| --- | --- | --- |
| 浏览器 / 展示层 | 页面 UI、聊天、气泡、动画播放、拖拽物理、输入与语音、日程查看器与桌宠小本本、调试面板、壁纸层/抽奖；定时空闲随机动作目前也在这一层 | `web/app.js`、`web/index.html`、`web/style.css` |
| 接口层 | HTTP 路由、请求校验、静态资源、JSON 响应与错误映射 | `app.py` |
| 决策 / 编排层 | 交互决策、日程时间决策、夜间规则、模型工具调用、夜间打扰、随机/旧定时器、壁纸刷新事件 | `backend/service.py`、`backend/schedule.py`、`backend/prompts.py` |
| 执行 / 领域层 | 夜间状态链、事件执行、消息原子完成、TTS/ASR、动作/表情选择、日程工具执行、壁纸抓取与生成 | `backend/schedule.py`、`backend/service.py`、`backend/wallpapers.py`、`backend/tts.py`、`backend/asr.py`、`backend/memes.py` |
| 数据 / 基础设施层 | SQLite、配置、内容语料、动画素材、外部模型与语音服务、壁纸池/归档 | `backend/db.py`、`backend/config.py`、`content/`、`assets/`、`models/`、`data/wallpapers/` |

## 2. 决策层拆解

| 决策对象 | 负责者 | 输入 | 输出 / 规则 |
| --- | --- | --- | --- |
| 用户聊天是否调用模型 | `PetService.chat` | 文本、最近历史、夜间状态 | 夜间不调 LLM，转 `schedule.disturb`；白天进入模型工具循环 |
| 聊天生成什么 | DeepSeek + `prompts.py` | persona、记忆、动作/表情候选、日程工具定义 | 回复文本、动作名、表情名、工具调用 |
| 模型能否改日程 | `PetService._generate_reply` + `ScheduleEngine.tool_call` | 原生 tool_calls | 只接受白名单工具；参数校验；系统事件保护；每日创建上限 |
| 什么时候有事件 | `ScheduleEngine` Planner | `event_definitions`、周期、截止日期、夜间配置、随机配置 | 确定性生成 `event_occurrences`；补发、取消过期夜间事件 |
| 先执行哪个事件 | `ScheduleEngine` Dispatcher | `status=ready`、`scheduled_at`、priority | 按优先级和到期时间取事件；普通事件在 tick 内顺序执行 |
| 夜间打扰怎么回 | `ScheduleEngine.disturb` | 触发来源、文本、夜间阶段、冷却/次数、安全关键词 | 小脾气句或安全短句；可能推迟 `mute.start`；安全回复不受冷却/上限限制 |
| 夜间状态 | `ScheduleEngine` + 配置 | 时间、晚安/早安、`mute.start/end` | `night_active`、`muted`、`sleeping`；周末起床时间独立 |
| 是否需要声音 | 服务端 `soundEnabled && !muted` + 前端静音状态 | 全局静音、用户声音开关 | 全局静音优先；前端点击音、TTS、浏览器语音兜底都受控 |
| 空闲随机动作 / 看日程 / 换背景 | 浏览器 `scheduleRandomAction` + 日程随机事件 | 页面是否忙碌、夜间状态、配置开关、`pet.schedule_browse_chance`、`pet.wallpaper_change_chance` | 浏览器端每页一个定时器；按概率选择“翻日程”“换背景”或随机动作；换背景检测到旧图/缺位时写 `wallpaper.refresh` 日程事件异步更新 |
| 壁纸池是否更新 | `WallpaperService.needs_refresh` + 日程事件 | 图库条目年龄、当前池数量、LLM 可用性 | 静态 3 天/动态 5 天过期；非当前过期或数量不足时安排延迟刷新；调试勾选只同步刷静态 |
| 抽中哪张壁纸 | `WallpaperService.draw` | 当前壁纸、pool 条目 | 排除当前项随机选择；选中后通过 `/api/state` 同步到其他页面 |
| 自动碎碎念 | `PetService._whisper_loop` / 日程 whisper 事件 | 间隔、夜间、LLM 可用性 | 旧循环独立于日程 tick；日程 whisper 走事件表 |

## 3. 事件机制现状

```mermaid
flowchart TB
    subgraph S[事件来源]
        U[用户聊天 / 语音]
        M[点击 / 拖拽 / 动作按钮]
        W[服务端自动碎碎念 loop]
        R[浏览器空闲随机动作 timer]
        T[Schedule tick: ready occurrences]
    end

    subgraph D[决策 / 编排]
        PS[PetService: chat_lock / 夜间门禁 / 模型工具]
        SE[ScheduleEngine: Planner + Dispatcher]
        NG[夜间 / 静音 / 打扰规则]
    end

    subgraph E[执行]
        O[event_occurrences 到期执行]
        SL[llm_at_run 慢任务]
        DS[disturb 同步打扰]
        FE[浏览器本地动画]
    end

    subgraph DB[数据]
        Q[(event_definitions / event_occurrences / event_logs)]
        MSG[(messages)]
    end

    U --> PS
    M --> NG
    M --> FE
    R --> FE
    W --> PS
    T --> SE
    PS --> SE
    SE --> NG
    SE --> O
    SE --> SL
    NG --> DS
    O --> Q
    O --> MSG
    SL --> Q
    DS --> Q
```

当前没有统一的进程内事件队列。实际执行边界是：

- `ScheduleEngine.tick()` 会按照优先级顺序处理到期的普通事件。
- `llm_at_run` 会为慢内容单独启动 `asyncio` task，不占用 tick。
- 浏览器端空闲随机动作是每个页面自己的定时器，不走服务端调度。
- `chat_lock` 约束聊天和手动碎碎念的生成，但不约束日程事件的执行。
- 数据库层通过事务、唯一键和原子完成接口保证消息、发送记录、句子使用记录和事件状态的一致性。

## 4. 一次请求的主要路径

1. 浏览器发 `POST /api/chat`，或前端轮询 `GET /api/state`。
2. `app.py` 校验参数，调用 `PetService`。
3. `PetService.chat` 在 `chat_lock` 内判断夜间状态：夜间转 `ScheduleEngine.disturb`；白天拼装系统提示和历史，调用 DeepSeek。
4. 模型返回文本、动作、表情或日程工具调用；工具调用经过 `ScheduleEngine.tool_call` 校验后写入事件表。
5. 回复写入 `messages`，更新 `latest_bubble`，前端轮询看到后展示气泡、表情和动画。
6. 时间路径由 `ScheduleEngine._run_loop` 驱动：每秒 tick，按需补发/重算事件，再按优先级处理到期实例。

## 5. 日程查看读取路径（v0.5.0.1）

人类日程查看器和桌宠小本本共用一条只读路径：

```text
web/app.js（📒 日程 / 小本本）
  -> GET /api/schedule?start=YYYY-MM-DD&end=YYYY-MM-DD
  -> app.py 参数校验
  -> ScheduleEngine.schedule_snapshot()
  -> Database.occurrences_between()
  -> event_occurrences（按天分组，包含 source=system 的内部事件）
```

- 这条路径不写数据库、不改事件状态、不调用模型，也不影响夜间链。
- 桌宠小本本仍由浏览器旧随机动作定时器触发，概率是 `pet.schedule_browse_chance`；它不是服务端事件，也没有进入统一队列。
- 小本本先翻今天再翻明天，自动滚动、悬停/按住暂停、思考动画循环都在浏览器层完成；小本本固定尺寸并始终位于桌宠上方，打开时让 `#stage` 临时允许溢出，避免矮窗口下被裁成半截。
- `🧪 调试` 面板的“自己翻看日程本”走同一条读取路径，延迟 5 秒触发，绕过概率但仍检查空闲/夜间等条件；“自己做个随机动作”跳过随机等待间隔。

## 6. 壁纸池与异步刷新（v0.5.0.7）

```text
web/app.js 调试/旧定时器
  -> POST /api/wallpapers/draw
  -> PetService.draw_wallpaper(refresh_static?)
  -> WallpaperService.draw / refresh_static
  -> GET /api/wallpapers/{id}/image|code
  -> 头顶抽奖卡片 + #wallpaperLayer

WallpaperService.needs_refresh()
  -> ScheduleEngine.request_wallpaper_refresh()
  -> event_occurrences: system.wallpaper_refresh (delayed)
  -> WallpaperService.refresh_async()
  -> data/wallpapers/pool.json + active/ + archive/
```

- 池子目标 5 静态 + 5 动态；`builtin.ocean` 永久保留，其余动态由 DeepSeek 生成自包含 HTML/CSS/JS/Canvas。
- 必应抓取同时请求 `HPImageArchive.aspx` 的 `idx=0` 与 `idx=8`，避免活跃图片日期用尽后无法刷新；失败时用动态壁纸补位。
- 旧图移入 `data/wallpapers/archive/`，目录与文件名只用 ASCII；不删除。
- 正常换背景只读当前 pool；过期/缺位通过 300 秒延迟事件异步修复。调试“触发更新壁纸”只同步刷静态，不刷新动态、不安排事件。
- 动态壁纸在 `sandbox="allow-scripts"` 的 iframe 中运行，生成时校验并注入 CSP，禁止外部网络、存储和跳转；抽奖缩略图复用同一份代码。
- 抽奖卡片由前端 `triggerWallpaperChange` 在桌宠头顶显示，选中后调用 `applyWallpaper`；`/api/state` 中的 `wallpaper.current` 让其他页面跟随。
- 切换成功后卡片收起，`celebrateWallpaperChange` 播放“点击回应-开心跃动”；聊天/拖拽/睡眠状态不会被覆盖。

## 7. 当前没有做的部分

- 通用事件队列、统一 worker、优先级队列和跨事件源串行执行。
- 把浏览器端空闲随机动作收编到服务端事件表。
- 前端动画/气泡统一待播队列或服务端 ACK。
- 失败重试、模型日程写操作的完整事务、随机模板变更后的未执行实例重算、`llm_at_run` 两阶段持久化（这些是此前复核时列出的代码缺口）。
