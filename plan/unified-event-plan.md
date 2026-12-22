# 统一事件入口与头顶窗口方案（全走日程表）

- 日期：2026-12-22
- 状态：**设计稿，未改代码**
- 关联方案：[schedule-system-plan.md](schedule-system-plan.md)、[night-mode-plan.md](night-mode-plan.md)
- 本文回答三个问题：
  1. “所有动作都走日程表”到底对不对；
  2. 旧前端定时器怎么写事件，才算真正一个触发点；
  3. 一天上千次随机动作，日程表能不能安排得过来。

---

## 0. 先说结论

### 0.1 对的部分

“所有**自主/定时/调试**动作在执行前都先成为 `event_occurrences` 里的一条记录，并且只由调度路径执行”，这个方向是对的。

这样做的收益是实打实的：

- 所有动作有统一台账，能查、能取消、能看跳过原因；
- 夜间、静音、无客户端、grace、失败重试只有一套判断；
- 前端不再各写一套随机逻辑和直接执行函数；
- 以后加游戏、音乐、视频、网页窗口，只需要新增事件动作和窗口 App，不用再接一个旁路。

### 0.2 需要修正的部分

我前面把“全走日程表”说得太满，有两个地方需要修正：

1. **不是把所有随机事件提前排进未来。**  
   25–70 秒一次、一天上千条的随机动作如果都提前生成，日程表会变成随机流水，用户看不了，也会把真正的时间安排冲掉。正确做法是：**事件表只保存已经确定要执行的那一条；高强度随机由服务端在触发时即时写入下一条。**

2. **把前端旧定时器改成“写事件”，还不够构成严格的一个触发点。**  
   只要它仍然在浏览器里跑，每个打开的页面都会有自己的定时器，就会重复写事件。要真正做到一个触发点，旧定时器的“触发职责”应该搬到服务端。浏览器只负责显示，不再负责决定什么时候做什么。

### 0.3 直接回答

- **全走日程表能安排得过来吗？**  
  能，但前提是“日程表是执行台账”，不是“未来所有随机时刻的完整预告”。固定事件、提醒、低频率随机继续提前排；高频随机由服务端只生成下一条。
- **旧前端定时器怎么处理？**  
  我建议：前端定时器删除，原来的间隔/概率配置搬到服务端，由**服务端 ambient writer** 负责随机和写事件。这样才是一个真正的触发点。
- **手动调试要不要走时间表？**  
  走。调试按钮不再直接调用动作，只调用统一事件接口，写入一条 `origin=debug` 的实例，`scheduled_at=now+5s`，由 Dispatcher 执行；5 秒延迟由日程时间表达，不再由浏览器 `setTimeout` 执行动作。
- **一个窗口、随机出现、配置网页、自动播放、所有在线页面尽量打开、缩小即可**：这六条按你已定的做；其中“所有设备都打开”按自用场景放宽，不要求严格同步/补发，详见 §7。

### 0.4 评审后的修订（与后文冲突时，以本节为准）

上一版方案有几个真实漏洞，必须补上：

1. **触发条件没有一起搬，不能只用“有活跃客户端”代替旧定时器的全部条件。**
   - 客户端在轮询 `/api/state` 时附带轻量状态：`visible`、`ready`。
   - `ready` 由客户端计算：页面可见、桌宠空闲、没有拖动、没有聊天发送中、没有打开日程查看器、没有头顶窗口、没有换背景。
   - 服务端维护每个客户端的状态，不再只记录“最近 25 秒内轮询过”。
   - **ambient 门控**：至少有一个可见且 ready 的客户端，就生成/执行随机环境事件；**不要求所有可见客户端都 ready**。
   - 不要求所有设备同步：某个在线客户端忙碌或隐藏时，它自己的宿主直接跳过这次显示，错过就错过，不排队、不补发、不做 ack。
   - `focused` 不再作为门控字段；保持旧定时器“页面可见但不一定聚焦”的行为。
   - 手动调试绕过 ambient 门控；所有在线客户端都收到最新命令，忙碌的客户端由宿主按 TTL 丢弃。
   - 提醒、夜间切换、问候仍沿用原来的“活跃客户端”规则，不要求 ready。

2. **窗口命令按“最新值”处理，不做可靠队列。**
   - 不搞 window feed、history、epoch、seq 游标，也不做 ack、离线补发、多标签页同步队列。
   - 服务端只保留一个 `latest_window`：`id`、`app_id`、`payload`、`created_at`、`ttl_sec`。
   - 客户端只记内存里的 `lastWindowId`：
     - 页面第一次拿到状态时，把当前 `latest_window.id` 记为已见，不重放旧窗口；
     - 后续只有 `id` 变化且未过 TTL、且本页面可见/ready 才打开；
     - 如果本页面忙碌或隐藏，就把这个 `id` 记为已见并跳过，之后不补开；
     - 一个轮询周期内出现多条命令时，只会看到最新一条，前面的直接错过。
   - 刷新页面会重新把当时的最新窗口记为已见，所以不会恢复旧窗口；新开的 tab 同理，错过就是错过。
   - 这不再是“所有设备都打开”的强保证：所有在线客户端看到的是同一个最新命令，愿意开、来得及开的开；忙碌/隐藏/离线/被覆盖的错过。

3. **ambient 需要闭环状态机，而不是“writer 醒来时看看有没有 pending”。**
   - 用**链式调度**：任意一条 ambient 到终态（done / skipped / failed / cancelled）后，由同一个调度循环在合适时间写下一条；不依赖 writer 自己的睡眠周期。
   - 没有可见 ready 客户端、夜间、静音时暂停链；恢复后按“上一条终态时间 + 随机间隔”继续，重启从数据库的 pending/最近终态恢复。
   - 同一时间最多一条 pending ambient，由数据库**部分唯一索引**保证，而不是只用单进程内存。
   - 为 `event_occurrences` 新增 `origin` 字段，取值如 `schedule` / `ambient` / `debug` / `model` / `user`；`source` 仍留在定义上表示归属。`origin=ambient` 的 pending 行由部分唯一索引限制。
   - 下一次时间冲突时**延后到下一个合法空位**，不再简单地“丢弃本次”；如果调度窗口内确实没有空位，则保留到下一个可执行时间。
   - `wallpaper.draw` 是新的不可逆动作，不能用“先抽再标 done”的普通执行方式：用 occurrence key 做幂等键，`WallpaperService` 保存该 key 的抽取结果；崩溃重试返回同一结果，避免二次抽奖。

4. **“即时交互不写事件”和旧日程方案“打扰回复也是事件”冲突，需要统一。**
   - 新的边界：
     - 即时交互：聊天回复、点击、拖动、手动碎碎念 → 不写 `event_occurrences`，直接调用统一执行层或前端表现层。
     - 手动换背景这类改变共享状态的动作仍走事件（`origin=user`），不因为“是用户点的”就绕过事件表。
     - 自主/定时/调试动作：走事件表。
     - 夜间打扰：**回复本身改为同步执行，不写 occurrence**；但打扰造成的静音事件取消/改排仍写事件、仍走日程。
   - 因此旧 `schedule-system-plan.md` 里“打扰回复本身也记为立即事件”的规则被本节修订。
   - 手动 `whisper()` 继续即时；自动 whisper 循环改为请求事件。
   - `/api/wallpapers/draw` 不再作为“自动/调试换背景”的执行入口；统一由 `wallpaper.draw` 事件执行。旧接口保留与否由兼容性决定，不再被宠物动作使用。
   - ActionExecutor 目前只是目标，不是既成事实；P1 前先做迁移清单，列清哪些直接路径要收口、哪些允许即时、哪些只是前端表现。

5. **动作定义、结果协议、安全边界要写死。**
   - 新增 definition：`system.window_open`（`window.open`）、`system.wallpaper_draw`（`wallpaper.draw`）、`system.ambient_action`（`random.action`）、`system.ambient_whisper`（`whisper`，`llm_at_run`）、`system.wallpaper_refresh_static`（只在 debug 使用）。
   - debug 和 ambient 复用同一批 definition，由服务端写入 `origin=ambient` / `origin=debug`；不能由客户端传 `source`。
   - debug 请求只能指定动作、白名单内的 `app_id` 和延迟；不能指定 priority/grace/definition、不能绕过保护定义。
   - `window.open` 和 `wallpaper.draw` 的执行结果放进窗口命令：壁纸命令携带本次抽取结果（selected + items/snapshot），客户端不再自己读取 `/api/wallpapers` 当前项来判断中奖结果。
   - 客户端收到壁纸窗口时，在抽奖动画结束前不应用其他来源的 `wallpaper.current` 更新；动画结束后再应用同一个结果。抽取失败就标记事件失败，不打开中奖窗口。
   - 调试入口不能信任客户端传来的 source；单独设置 debug 入口。按后续要求，调试入口不再限制本机访问，也不再要求令牌；对 `app_id`、延迟、pending 数量、触发频率做上限。
   - 所有对外 HTTP 入口当前监听 `0.0.0.0`；调试入口已按后续要求对局域网开放，其他新增的触发入口仍必须明确权限，不能默认暴露成“谁都能远程触发宠物动作”。

---

## 1. 现状：现在到底有几条触发路径

| 路径 | 现在由谁直接执行 | 是否已经入事件表 | 问题 |
|---|---|---|---|
| 旧前端随机定时器：翻日程 / 换背景 / 随机动作 | 浏览器 `scheduleRandomAction` | 否 | 多标签页会重复；动作没有事件日志；和服务端随机事件互斥后，翻日程/换背景会一起停 |
| 调试面板 | 浏览器 `scheduleDebugAction`，5 秒后直接调用 | 否 | 调试动作不入日程；刷新路径和正式路径不一致 |
| 旧 `whisper` 循环 | 服务端 `_whisper_loop` 直接调用 | 否 | 和日程随机碎碎念是两套来源，本质仍是旁路 |
| 服务端固定事件 | Planner → Dispatcher | 是 | 正常 |
| 服务端 `daily_random` | Planner → Dispatcher | 是 | 正常，但频率低，不能代替 25–70 秒的环境动作 |
| 壁纸刷新 | `wallpaper.refresh` → Dispatcher | 是 | 正常；它是后台任务，不是头顶窗口 |
| 聊天、点击、拖动、TTS 等即时反应 | 请求-响应同步处理 | 否 | 不属于“自主动作”，本文建议不纳入 |

所以现在的代码里，**执行入口不止一个**。你要求收成一个，这是合理的。

### 1.1 迁移边界（不把“即时”和“事件”混成一条规则）

| 类别 | 例子 | 走不走 occurrence | 执行位置 |
|---|---|---|---|
| 自主/定时动作 | 夜间/静音、问候、提醒、ambient 翻日程/换背景/随机动作/网页窗口、自动 whisper、壁纸刷新 | 走 | Dispatcher → ActionExecutor |
| 调试动作 | 调试面板 5 秒后执行浏览/换背景/随机动作/窗口 | 走，`origin=debug` | Dispatcher → ActionExecutor |
| 用户手动改变共享状态 | 手动换背景、手动打开配置窗口（如果做） | 建议走，`origin=user` | Dispatcher → ActionExecutor |
| 即时服务端响应 | 聊天回复、手动 whisper、夜间打扰回复、TTS/ASR 响应 | 不走 | 请求处理器 → ActionExecutor |
| 即时前端表现 | 拖动、点击抖动、气泡渲染、音频播放、窗口宿主渲染 | 不走 | 前端表现层 |
| 夜间静音的副作用 | 打扰导致 `mute.start` 取消/改排 | 走 | Dispatcher/事件写入，回复本身不走 |

判断标准不是“是不是用户触发”，而是：

- 是否改变全局共享状态或需要跨端同步；
- 是否需要被日程表审计、取消、改排；
- 是否需要按夜间/静音/可见/ready 规则门控。

满足任一条的自主或共享状态动作走事件；单纯聊天回复和本地视觉反馈不走。夜间打扰是混合情况：**回复**是即时响应，**静音改排**是事件副作用。

---

## 2. 这里的“一个触发点”应该怎么定义

建议把“触发点”拆成三个概念，否则“一个触发点”和“不写日程”会互相冲突：

- **唯一动作执行层**：`ActionExecutor.execute(action, payload, context)`。  
  这是唯一真正执行动作的代码：改夜间/静音、发气泡、播动画、开窗口、换壁纸等都在这里。
- **调度执行器**：`ScheduleEngine` 的 Dispatcher。  
  它只做“到点取出 occurrence → 调 ActionExecutor → 标记状态”，不包含动作实现。
- **唯一事件入口**：服务端 `request_event(...)`。  
  所有自主/定时/调试动作先在这里生成一条 occurrence，再交给 Dispatcher。
- **即时入口**：聊天、点击、拖动等请求处理器。  
  它们不写 `event_occurrences`，但在收到请求的当下直接调用同一个 `ActionExecutor.execute(...)`。
- **客户端不是触发点**：浏览器只轮询 `/api/state`，收到 `latest_window` / `latest_animation` / `latest_bubble` 后显示；  
  浏览器删除“自己决定做什么、自己调用动作”的随机定时器。

这样两条路径是：

```text
定时动作：request_event → occurrence → Dispatcher → ActionExecutor
即时动作：请求处理器 → ActionExecutor
```

两者只在“什么时候触发”上不同，**动作实现只有一份**。

如果你说的“一个触发点”是连聊天/点击都必须经过 Dispatcher，那它们也得先写 occurrence 再等调度；我不建议这样做，因为会引入不必要的延迟、写放大和“用户刚点完还要等下一个 tick”的体验问题。更合理的是：**调度只有一个 Dispatcher，执行只有一个 ActionExecutor；即时请求只是执行层的另一个入口。**

即时动作的执行原则：

- 聊天：`POST /api/chat` 内完成模型调用，正常写入 `messages`；动画 / 表情 / 气泡通过 ActionExecutor 立即执行，不创建 occurrence；
- 点击 / 拖动：`POST /api/disturb` 或前端即时反馈路径响应，不创建 occurrence；
- 夜间打扰回复：仍然走 `disturb` 的同步逻辑，但复用同一套消息/动画执行函数；
- 即时动作可以写普通应用日志、聊天记录，但**不写 `event_occurrences`，也不在日程表里排队**；
- 即时动作不受 Dispatcher 的 `scheduled_at / grace / batch_cap` 控制，但复用同一套夜间、静音、内容选择、发布状态逻辑。

在这个定义下，可以同时存在多个**事件来源**（服务端 ambient writer、调试 API、模型日程工具、Planner），但它们都只做同一件事：调用 `request_event` 写入日程。真正执行动作的只有 ActionExecutor。

---

## 3. 方案总览

```text
                 ┌──────────────────────────────┐
                 │ 服务端 ambient writer        │
                 │ 随机间隔、权重、状态检查     │
                 └──────────────┬───────────────┘
                                │ request_event
┌──────────────┐                │
│ 调试 API     │───────────────┤
├──────────────┤                │
│ 模型日程工具 │───────────────┤
├──────────────┤                │
│ 固定 Planner │───────────────┤
└──────────────┘                ▼
                    event_occurrences（唯一台账）
                                │
                                ▼
                    ScheduleEngine Dispatcher
                    （唯一调度执行器，按时间/优先级取到期事件）
                                │
                                ▼
                        ActionExecutor
                        （唯一动作实现层）
                                │
        ┌───────────────────────┼───────────────────────┐
        ▼                       ▼                       ▼
   latest_bubble          latest_animation        latest_window
   消息/气泡               动画/动作               头顶窗口命令
        │                       │                       │
        └───────────────────────┴───────────────────────┘
                                │
                        所有活跃浏览器轮询
                        /api/state 后只负责显示

    聊天 / 点击 / 拖动等即时请求 ──> 同一个 ActionExecutor
    （不写 event_occurrences，直接立即执行）
```

关键变化：

1. 前端旧定时器不再直接做翻日程、换背景、随机动作。
2. 服务端 ambient writer 只写事件，不直接执行；执行仍然由 Dispatcher → ActionExecutor 完成。
3. 调试按钮只请求事件；5 秒后由 Dispatcher 执行。
4. 新增 `latest_window`：让事件能命令在线客户端打开最新的头顶窗口；只保留最新值，不保证每台设备都开、不补发。
5. 现有 `latest_animation` 是同类通道的先例，窗口命令照着它做，但带 `app_id` 和 TTL。

---

## 4. 事件怎么生成：两种节奏

### 4.1 提前规划的事件

继续由现有 Planner 负责：

- 夜间切换、静音开始 / 结束；
- 固定问候；
- 用户提醒、模型创建的一次性事件；
- 低频率的 `daily_random`，如少量随机动作 / 表情 / 碎碎念；
- 壁纸异步刷新。

这些时间是可预期的，提前生成没有问题。

### 4.2 高频环境事件：一条链，不是 writer 睡眠

旧前端定时器负责的翻日程、换背景、随机动作，以及新的网页窗口，属于“随机出现”的环境动作。

不建议提前排一天。建议：

- **链式调度**：一条 ambient 到终态后，由同一个调度循环在下次合适时间写下一条；不另起 `sleep(随机秒)` 的 writer；
- 只有**一条 pending ambient**，由数据库部分唯一索引约束；
- 同一时间没有 pending 时，调度循环根据“上一条 ambient 终态时间 + 随机间隔”判断何时写；
- 重启后从数据库里的 pending / 最近终态恢复，不依赖进程内睡眠；
- 调度循环本身仍是 `ScheduleEngine._run_loop`，不新增第二个 timer。

这样日程表里永远只看到“已经确定的那一条”，不会出现一天上千条未来随机事件，也不会因为 writer 睡眠错过执行。

### 4.3 什么时候写

调度循环每次 tick（以及 ambient 终态后）按下面顺序决定：

1. 已有 pending ambient：不生成，避免叠加。
2. 夜间、静音：暂停链。
3. 没有可见且 ready 的客户端：暂停链；隐藏页面不参与门控。
4. 至少一个可见 ready 就继续；不要求所有可见客户端 ready，其他客户端自己跳过。
5. 距离上一条 ambient 终态还不够随机间隔：等待。
6. 通过服务端权重选出动作类型：
   - 翻看日程本；
   - 换背景抽奖；
   - 随机动作；
   - 配置的网页窗口。
7. 找合适执行时间，写入 `origin=ambient` 的 occurrence。
8. 下次 Dispatcher tick 到点执行；执行完成/跳过/失败/取消后再接链。

这里的“可见且 ready”来自客户端随 `/api/state` 轮询上报的状态；`active_clients` 仍然用于提醒、问候等非 ambient 规则，不能替代 ready 门控。

### 4.4 “根据已经安排的事件合适安排执行时间”

不是简单 `scheduled_at = now`。建议加一个**空位查找**：

```text
candidate = max(now + 1 秒, 上一条 ambient 终态时间 + 随机间隔)
检查从 candidate 开始、向 ambient_max_delay_sec 内扫描的 pending 事件：
    如果有事件的 scheduled_at 落在 candidate 前后 guard_sec 内：
        candidate = 该事件 scheduled_at + guard_sec
如果扫描到窗口尽头仍没有空位：
    顺延到窗口之后的下一个合法空位，不丢弃这一轮
把 ambient occurrence 写在这个 candidate
```

行为：

- 不会在用户提醒、夜间切换、固定问候的同一秒硬闯；
- 不会在夜间/静音期间执行；
- 如果接下来一段时间全被占满，本轮顺延，不会因为“放弃后又立刻重试”形成忙循环；
- 具体 `guard_sec`、`ambient_max_delay_sec` 作为配置，第一版可用 10 秒和 120 秒。

对于窗口类动作，再加一层：

- 两次窗口类 ambient 至少间隔 `window_min_gap_sec`；
- 客户端同一时间只允许一个窗口，新命令在宿主队列里最多保留一条；
- 服务端不等待客户端 ack，也不能保证用户已经关窗；`window_open` 作为客户端 ready 状态的一部分参与门控，最终兜底仍是客户端宿主；
- 不因为等待客户端关窗而新增 ack 协议。

### 4.5 手动调试

调试按钮走同一入口：

```text
POST /api/debug/events/request
  { kind: "browse|wallpaper|random_action|window|refresh_static", delay_sec: 5 }
```

- 服务端写入 occurrence，`scheduled_at = now + 5s`，`origin=debug`；origin 由服务端写，不接受客户端传入；
- 不发生浏览器内的 `setTimeout(动作)`；
- 到点由 Dispatcher 执行；
- 调试事件在日程表里可见，日志里可查；
- 如果目标是窗口，且点击时没有活跃客户端，按无客户端策略跳过；
- 如果目标窗口在某个客户端正好忙碌，客户端按 TTL 排队或丢弃，不影响其他客户端；
- 如果目标是 `refresh_static`，也作为事件执行，不再直接调用 `WallpaperService.refresh_static()`。

这样“手动执行”和“自动执行”是同一套执行路径，只差 origin 和调度时间。

---

### 4.6 全局剩下的调度定时器

按这个方案，决定“宠物什么时候做什么”的定时器只剩 **1 个**：

- `ScheduleEngine._run_loop` 的 1 秒调度循环。

ambient writer **不另起定时器**：

- 不开第二个 `asyncio.Task`；
- 不写 `while True: sleep(random)` 的第二个循环；
- 它在同一个 `_run_loop` 里维护 `next_ambient_at`，到点只负责 `request_event` 写一条 occurrence；
- 同一次 tick 里仍然由同一个 Dispatcher 执行到期事件。

其他原来像定时器的路径都收口：

| 原路径 | 处理后 |
|---|---|
| 前端 `randomActionTimer` | 删除；由服务端调度循环驱动 ambient writer |
| 前端调试的 5 秒执行定时器 | 删除；改为事件的 `scheduled_at=now+5s` |
| 服务端 `_whisper_loop` | 收口进同一个调度循环，或由 ambient 事件触发 |
| 壁纸刷新 | 由 `wallpaper.refresh` 事件触发，额外任务只负责执行，不决定时间 |
| Planner 的 ensure | 仍在同一个调度循环里低频检查，不单独起定时器 |

仍然存在的“非调度定时器”：

- 前端 `pollTimer`：只负责轮询 `/api/state` 显示状态，不决定动作；
- 前端动画、抽奖播放、提示消失、录音超时等 UI 计时器：只做展示/交互，不做宠物动作调度；
- LLM/TTS 内部的等待重试：属于请求内部重试，不是日程触发。

所以“全局一个定时器”这句话需要限定为：**决定自主动作时间和执行顺序的调度定时器只有一个；显示层仍会有轮询和动画计时器，但它们不触发动作。**

---

## 5. 旧前端定时器：我建议怎么处理

### 5.1 方案 A（推荐）

**删除前端旧的执行定时器，把它的职责搬到服务端 ambient 链式调度。**

具体：

- `web/app.js` 不再自己决定翻日程 / 换背景 / 随机动作；
- 前端保留的只是显示逻辑（渲染 `latest_*` 和 `latest_window`）；
- 读取原配置：`pet.random_action_enabled`、`random_action_min_sec`、`random_action_max_sec`、`schedule_browse_chance`、`wallpaper_change_chance`；
- 新增配置：`headwindow_chance`（配置网页/头窗口的随机权重）；
- 服务端 ambient 调度按这些权重生成事件；
- 服务端检查可见/ready 客户端，不再只看 `active_client_count`，以接近原来“没有页面/桌宠不空闲就不触发”。

这样才满足：

- 严格一个触发点；
- 多标签页不会重复；
- 事件可记录、可跳过、可重放；
- 页面刷新不会重建定时器导致节奏变化。

### 5.2 方案 B（不推荐）

**保留前端定时器，但让它只调用写事件 API。**

- 每个页面 25–70 秒调用一次一个专用的“写事件”接口（方案 B 才需要；不是当前 debug 入口）；
- 服务端去重：已有 pending ambient 时不新建；
- 多个页面同时轮询时，由服务端合并请求；
- 浏览器定时器不再执行动作。

缺点：

- 严格说仍是多个触发源；
- 多端时依赖服务端去重，节奏会抖；
- 页面关闭/后台节流会让“随机出现”受浏览器调度影响；
- 仍然需要一套请求去重协议。

如果保留前端定时器是为了“少改服务端”，那实际上会引入新的去重复杂度；如果是为了“严格一个触发点”，则应该选 A。

### 5.3 旧 `whisper` 循环也建议收口

现有 `_whisper_loop` 也是服务端直接执行，不是事件。为了一致，建议一起迁：

- 当 `schedule.random_events_enabled` 且随机碎碎念已由 Planner 接管时，关闭旧循环（现状已有类似规则）；
- 否则旧循环不再直接 `self.whisper()`，而是请求一条 `ambient_whisper` 事件；
- `ambient_whisper` 使用现有的 `llm_at_run` 慢任务路径，不阻塞固定事件；
- 这样旧语音/碎碎念也不再是旁路。

这项不是“旧前端定时器”的字面要求，但按“所有自主动作走事件”的目标，建议一并做。

### 5.4 不纳入事件表的东西

以下属于用户交互的即时反应，不建议塞进日程表：

- 聊天回复、表情包回复；
- 点击、拖动、挠痒、摸头等即时反馈；
- 用户手动读一句话、手动开关声音；
- TTS 合成请求；
- 聊天接口被调用时立刻发生的对话；
- 夜间打扰的回复本身（静音改排仍走事件）。

理由：这些是“请求 → 立即响应”，强行写日程会：

- 让动作延迟一个调度周期；
- 把日程表塞满；
- 需要额外的事务/立即执行语义；
- 对用户没有可观察的调度价值。

注意：**手动换背景、手动打开共享配置窗口**不在这里。它们改变全局共享状态，应走 `origin=user` 的事件，避免出现“聊天不走事件，但换背景又绕过事件”的两套规则。

如果你说的“所有动作”包含聊天，那就需要另定“立即事件”协议；第一版我建议只统一**自主/定时/调试动作**。

---

## 6. 头顶窗口系统

### 6.1 一个宿主，而不是每个功能一个浮层

新增 `HeadWindowHost`（前端）：

- 负责定位、尺寸、z-index、关闭、暂停/恢复、点击外部、Esc；
- 锚在桌宠头顶，随桌宠拖动；
- 用 `getBoundingClientRect` 计算，窗口过大时按视口缩小，不能盖住顶栏/聊天框；
- 同一时间只显示一个窗口；
- 新的窗口命令到来时：
  - 当前没窗口：立即打开；
  - 当前有窗口：最多保存一条“待打开”，当前关闭后再打开；
  - 后续命令覆盖旧待打开，不无限堆队列；
- 所有窗口统一关闭按钮；
- 页面隐藏时暂停动画/音频（`visibilitychange`）；
- 夜间/全局静音时，媒体类 App 暂停或有“静音打开”的降级；
- iframe 采用最宽松策略：默认不设 `sandbox`，不主动加权限白名单，浏览器支持的能力尽量全开；
- 窗口内的 App 只管渲染和业务，不再自己算头顶位置。

### 6.2 App 注册

现有两个功能改成 App：

| App ID | kind | 来源 | 说明 |
|---|---|---|---|
| `schedule-notebook` | dom | 现有小本本 | 打开后自己读 `/api/schedule`，按今天/明天播放 |
| `wallpaper-lottery` | dom | 现有抽奖 | 服务端已经完成抽取，App 读 `/api/wallpapers` 当前项并播放抽奖 |
| `web:<id>` | iframe | 任意 URL | 配置什么就加载什么，不做白名单 |
| `game:<id>` | iframe | 后续 | 本地小游戏，先预留 |
| `media:<id>` | media | 后续 | 原生 `<audio>` / `<video>`，先预留 |

App 描述建议：

```js
{
  id: "web.example",
  title: "示例页面",
  kind: "iframe",              // dom | iframe | media
  source: "https://...",       // iframe / media 使用
  size: { width: 320, height: 220 },
  interactive: true,
  audio: false,
  available: true
}
```

`iframe` 类型不要求 `sandbox` / `allow` 字段；宿主默认不设 `sandbox`，权限尽量放开。配置里如果想覆盖，也按“能放开就放开”处理。

服务端的窗口命令只携带 `app_id` 和必要参数，例如：

```json
{
  "id": "window-event-123",
  "app_id": "schedule-notebook",
  "title": "翻看日程本",
  "payload": {},
  "created_at": 176...,
  "ttl_sec": 60
}
```

### 6.3 现有两个功能的接法

**翻看日程本**

- 服务端 `window.open` 事件的 `app_id = schedule-notebook`；
- Dispatcher 只写 `latest_window`，不关心日程内容；
- 客户端宿主打开窗口，App 调 `/api/schedule`；
- 原来的 `#scheduleNotebook` 从 `#pet` 内部移出，变成宿主的一个 App 容器；
- 原有自动翻页、悬停暂停、思考动画保留。

**换背景抽奖**

- 旧流程是前端 `POST /api/wallpapers/draw` 后自己显示抽奖；新流程是服务端 `wallpaper.draw` 事件先抽；
- 事件执行时用 occurrence key 做幂等键调用 `WallpaperService`，更新 `current`，必要时安排 `wallpaper.refresh`；
- 窗口命令携带本次抽取结果（`selected` + `items/snapshot`），App 不自己重新读取当前项来判断中奖；
- 所有客户端显示同一个中奖结果，不再各自抽一次；
- 客户端在处理远程 `wallpaper.current` 更新前先处理窗口命令；抽奖动画期间暂缓应用其他来源的背景变更，动画结束后再应用同一个结果；
- 抽取失败：事件失败，不打开中奖窗口；
- 成功后的开心动画仍由客户端播放，但触发时机来自事件执行结果。

### 6.4 一个窗口 / 所有设备

- 服务端只发布一个 `latest_window`（最新命令），不保存历史，也不做可靠队列；
- 客户端首次拿到状态时，把当前 `latest_window.id` 记为已见，不打开旧窗口；
- 后续只有 `latest_window.id` 变化、未过 `ttl_sec`、本页面可见且 ready 时，才打开；
- 客户端忙碌或隐藏时，把这个 `id` 记为已见并跳过，之后不补开；
- 同一个轮询周期出现多条命令，只看到最新一条，前面的错过；
- 刷新页面、新开 tab 都会跳过当时已经存在的那条窗口命令；
- 每台设备/每个 tab 的宿主仍只显示一个窗口，但不同设备之间不要求同步关闭、不要求 ack；
- `ttl_sec` 过期后不再打开；
- 不做离线补发、不做重试。**错过就错过**，这是自用场景接受的取舍。

### 6.5 网页、媒体、游戏

**本项目是自用环境，iframe 采用最宽松政策：不设任何我们自己的安全限制，能放开的全放开。** 只保留浏览器自身无法绕过的限制。

- 配置的网页用 iframe；**任意 URL 都能填，不做协议、域名、端口、路径白名单**；
- 默认不设 `sandbox`，不主动加 `allow` 限制，浏览器支持的能力尽量全开（自动播放、全屏、弹窗、顶层跳转、表单、下载、摄像头/麦克风、定位、剪贴板等）；
- 只保留浏览器本身的限制：对方站点可能通过 `X-Frame-Options` / CSP 拒绝嵌入，页面里显示失败提示和“新标签页打开”按钮；
- 网页内的音视频能否自动播放仍取决于站点和浏览器；宿主尽量放开，失败时提供“点击播放”；
- 本地游戏/媒体后续通过 `game:<id>` / `media:<id>` 接入；本轮只做宿主支持和配置网页，不凭空造游戏内容；
- 不承诺浏览器引擎级别的任意网页浏览：iframe 能嵌的任意 URL 都可以；对方拒绝嵌入或需要完整登录/验证码时仍需 WebView2/Electron/远程浏览器。

#### 6.5.1 iframe 的边界与替代技术

iframe 不是“万能网页容器”，它只受浏览器自身的同源/嵌入策略限制；我们自己不再加白名单、sandbox 或权限最小化。剩下的边界按内容来源分：

| 内容 | 推荐技术 | 说明 |
|---|---|---|
| 日程本、抽奖、设置面板 | 原生 DOM / Web Component | 第一方 UI，直接复用页面状态，不需要 iframe。
| 小游戏、动画 | Canvas / WebGL / 普通 DOM | 第二模块自己写逻辑，性能最好；只有第三方或不可信代码才需要 iframe。
| 本地音乐、视频 | 原生 `<audio>` / `<video>` | 直接控制播放、暂停、静音、夜间联动；不受 iframe 源限制。
| 配置好的外部网页 | iframe，任意 URL，无白名单、无 sandbox | 只要浏览器和对方站点允许嵌入就加载；不再加我们自己的限制。
| 拒绝嵌入/需要完整浏览器的网页 | 真正的浏览器引擎 | 浏览器同源和 `X-Frame-Options` 不能由 iframe 绕过；桌面壳用 WebView2/Electron，或服务端浏览器串流。
| 第三方/AI 生成的互动内容 | iframe，默认不隔离 | 自己使用时不设沙箱；风险由使用环境承担。

需要明确的限制：

- `X-Frame-Options: DENY/SAMEORIGIN` 和 CSP `frame-ancestors` 是网站主动拒绝嵌入，iframe 本身没有合法手段绕过；如果一定要嵌，只能另做服务端代理剥离响应头（会破坏登录、Cookie、CORS、导航）或换浏览器引擎。按“最宽松”的要求，代理方案可以作为可选项，但默认不做。
- 本轮**不设置 `sandbox`**，也不做权限最小化；第三方页面保留正常的 Cookie/localStorage 行为。第三方 Cookie 是否可用仍由浏览器决定。
- 宿主对 iframe 不再主动禁用功能，尽量给全 `allow`（自动播放、全屏、弹窗、摄像头/麦克风、下载、顶层跳转等）；浏览器和对方站点仍然可能拒绝。
- iframe 里的页面不能直接访问宠物主页面 DOM，这是浏览器同源策略，不是我们的配置限制；需要通信时走 `postMessage`，自己使用场景不再强制来源白名单。
- Web Component / Shadow DOM 只解决样式隔离，不是安全沙箱；本项目不再用它们做“不可信网页隔离”。
- Electron/WebView2 能做真正的嵌入式浏览器，但它是桌面壳方案：
  - 不能运行在手机浏览器里；
  - 需要改变部署形态；
  - Electron 应使用 `WebContentsView` 等方案，不要依赖已不推荐的 `<webview>` 标签。
- 服务端远程浏览器（Chromium + 截图/WebRTC 串流）能绕开 `X-Frame-Options`，但延迟、资源、登录、安全隔离成本都明显更高，不适合作为桌宠的第一版能力。

因此当前方案的正确边界是：

- **第一方 App 不用 iframe**：日程本、抽奖、未来自己写的游戏/播放器直接走 DOM/Canvas/原生媒体。
- **配置的外部网页用 iframe**：任意 URL 都可以填，不设白名单/sandbox/权限最小化；能不能嵌由浏览器和对方站点决定。
- **拒绝嵌入的网页才需要浏览器引擎**：这不是我们加的限制，是 iframe 自身做不到；需要时再选 WebView2/Electron 或服务端浏览器，不在本轮承诺。

### 6.6 自动播放

- 事件/随机触发不在用户手势内，浏览器可能拦截音频；
- 策略：
  1. 先尝试自动播放；
  2. 被拒绝时显示显眼的“播放”按钮，用户点击即可（你已同意 JS 点击）；
  3. 页面有用户交互后重试；
  4. 夜间/全局静音优先于播放；
- iframe 的 `allow` 宿主尽量放开；自动播放能否成功仍由浏览器和 iframe 内站点决定。

### 6.7 缩小

- 桌面端以桌宠头顶为中心；
- 窗口宽度超过视口剩余空间时，先缩小宽度，再缩小高度；
- 移动端窄屏可以缩放到视口宽度以内，不强行贴边；
- 具体用 CSS `max-width/max-height` + 宿主计算，不用负坐标出屏。

### 6.8 以后新增事件，怎么做到“只加一处”

这部分就是“事件统一”的落地约定。目标是：**以后加一个新事件，不需要改 Dispatcher、不需要加定时器、不需要再写一套窗口定位和清理逻辑。**

把一层事件拆成四个角色：

| 角色 | 负责什么 | 举例 |
|---|---|---|
| 事件定义 | 什么时候触发、动作是什么、内容怎么准备 | `system.ambient_window`、用户的一次性提醒 |
| 动作 handler | 这个动作具体做什么 | `window.open`、`wallpaper.draw`、`random.action` |
| 触发来源 | 谁在什么时候请求一条事件 | 服务端 ambient writer、调试 API、模型技能、固定 Planner |
| 窗口 App | 窗口里显示什么 | 日程本、抽奖、贪吃蛇、音乐播放器、配置网页 |

新增事件时按下面的表判断：

| 想加的功能 | 需要新增 | 不需要改 |
|---|---|---|
| 新的提醒 / 固定消息 | 事件定义或用户数据；复用 `reminder` / `message.fixed` | Dispatcher、定时器、前端窗口 |
| 新的自主动作，如伸懒腰、换表情 | `ActionExecutor` 里的 action handler；事件定义；ambient 权重 | Dispatcher、调度循环、前端窗口定位 |
| 新的头顶窗口 / 小游戏 / 播放器 | 前端 App 注册；配置；复用 `window.open` | 服务端 Dispatcher、新增计时器、新建轮询通道 |
| 新的后台动作，如清理、天气 | `ActionExecutor` 的 handler；事件定义 | 前端窗口、新的调度循环 |
| 新的触发来源，如模型、语音指令 | 调用 `request_event(...)`；必要时加权限/白名单 | Dispatcher、已有动作实现 |
| 新的外部网页 | 在 `headwindow.apps` 配置 URL；复用 `window.open` | 后端代码、Dispatcher |

后端建议约定：

- 动作采用注册表，而不是继续加 `if/elif`：

```python
ACTION_HANDLERS: dict[str, ActionHandler] = {}

@register_action("window.open")
async def window_open(payload, ctx):
    ...
```

- 每个 handler 接收统一的 `ActionContext`：
  - `origin`：`ambient` / `debug` / `model` / `schedule` / `user`；
  - `occurrence_id`（即时动作可为空）；
  - `now`、`night`、`muted`、`active_client_count`、`ready_client_count`、`visible_client_count`；
  - 只读的 `payload`。
- 新 handler 不自己创建定时器，不自己判断“什么时候执行”；时间只由事件定义和 Dispatcher 决定。
- 动作能否被模型创建由白名单控制，不能因为注册了 handler 就自动向模型开放。
- 需要慢任务的动作（LLM、图片生成、远端请求）标记为 slow，执行器独立任务跑，不阻塞调度循环。

前端建议约定：

- App 用 manifest 注册，宿主统一处理定位、窗口大小、关闭、TTL、焦点；iframe 权限尽量放开，不设 sandbox。
- App 只实现：
  - `mount(ctx)`：创建内容；
  - `unmount()`：清理；
  - 需要时 `pause()` / `resume()`。
- 新窗口 App 不自己计算头顶位置，不自己起随机定时器。
- 新网页只改配置，不改宿主代码。

“只加一处”的实际效果：

- 加一个配置网页：**只改配置**；
- 加一个本地游戏/播放器：**注册一个 App + 配置**；
- 加一个非窗口动作：**加一个 handler + 一个事件定义**；
- 加一个触发方式：**调用 `request_event`**；
- 不需要再添加 `setTimeout`、`while True`、`asyncio.create_task` 来决定动作时间。

这套约定的核心不是“事件多”，而是：**事件定义、动作实现、触发来源、窗口展示各自独立；改一层不会牵动其他层。**

### 6.9 与 MCP / Skill 的关系（类比，不是同一个东西）

这个方向和 Agent 工具里的 MCP / Skill 有相似之处，但不要直接把底层做成 MCP：

| 概念 | 相似点 | 不同点 |
|---|---|---|
| MCP Tool | 有注册、描述、参数 schema、按名称调用 | MCP 是 Agent 客户端与外部工具的协议；不负责“什么时候执行”，也不自带日程、审计和夜间/静音门 |
| Skill | 把“怎么做”打包给 Agent | Skill 主要是指令/流程/脚本，不是运行时定时器，也不是安全沙箱；不能替代事件表 |
| 我们的事件定义 | 有触发时间、动作、参数 | 偏向自动化规则，如固定 Planner、ambient、提醒；不只是模型调用 |
| 我们的 ActionRegistry | 类似工具注册表 | 运行在宠物服务内部；调用者可以是调试、日程、ambient，不一定是模型 |
| 我们的 HeadWindow App | 类似 UI 扩展/资源 | 由宿主统一渲染、定位、沙箱和清理；不是 MCP 的 tool 定义 |
| `request_event` | 类似“调用一个能力” | 它先把动作写成事件，再由 Dispatcher 执行；可以立即，也可以定时 |

可借鉴 MCP 的地方：

- 每个 action 用 `id / title / description / input schema / permission` 描述；
- 提供 `list_actions` 这种能力清单；
- 模型只看到白名单内的 action；
- 未来如果要把宠物开放给外部 Agent，可以把 `ActionRegistry` 直接映射成 MCP tools，把 `request_event` 暴露成一个 MCP 工具。

不建议直接套 MCP 的地方：

- MCP 本身不解决“25–70 秒随机”“今晚 23 点执行”“夜间跳过”“一个头顶窗口”；
- 把每个动作都做成 MCP server 会加重部署和协议复杂度；
- 事件表、Dispatcher、ActionExecutor 仍是宠物自己的调度和执行底座；
- 模型调用只是触发来源之一，不能绕过用户配置和权限。

可以理解为：

```text
MCP / Skill        = 对外暴露给 Agent 的能力和说明
ActionRegistry     = 宠物内部的能力注册表（未来可导出成 MCP tools）
Event definitions  = 自动化规则/日程
Dispatcher         = 唯一调度器
HeadWindowHost     = 内容展示宿主
```

所以这项工作不是“再做一个 MCP”，而是先把宠物内部的动作和事件做统一；以后需要时，再把内部能力适配成 MCP/Skill 式的对外接口。

---

## 7. 配置、接口、数据

### 7.1 新配置建议

```json
{
  "pet": {
    "random_action_min_sec": 25,
    "random_action_max_sec": 70,
    "schedule_browse_chance": 0.18,
    "wallpaper_change_chance": 0.10,
    "headwindow_chance": 0.10
  },
  "ambient": {
    "ambient_max_delay_sec": 120,
    "ambient_guard_sec": 10,
    "window_min_gap_sec": 20
  },
  "headwindow": {
    "enabled": true,
    "apps": [
      {
        "id": "web.example",
        "title": "示例页面",
        "kind": "iframe",
        "url": "https://example.com/",
        "width": 320,
        "height": 220,
        "weight": 1,
        "enabled": true
      }
    ]
  }
}
```

说明：

- `headwindow_chance` 建议新增，用来控制“打开配置网页”的总概率；没有配置 App 时为 0；
- 多个网页按各自 `weight` 选；
- 随机动作的权重是 `1 - 翻日程 - 换背景 - 网页窗口` 的剩余部分，避免概率和不等于 1；
- 如果配置概率和大于 1，服务端归一化，不直接报错；
- 原有 `schedule.random_*` 保留给“定时的低频率随机”使用；高频环境动作不靠这些每日计划；
- `headwindow.apps[].url` 可以填任意 URL，不做协议/域名/端口白名单；iframe 不设 sandbox，也不做权限最小化；
- 仍然只有浏览器/对方站点的限制：拒绝嵌入、第三方 Cookie 被拦、自动播放被拒这些无法由配置绕过。

### 7.2 事件动作

建议新增/保留：

| 动作 | 来源 | 执行 |
|---|---|---|
| `window.open` | ambient / debug / model 不开放 | 写 `latest_window`，客户端打开 App |
| `wallpaper.draw` | ambient / debug | 服务端按幂等键抽一次，隐藏结果随窗口命令发布，必要时排刷新 |
| `random.action` | ambient / 原有随机事件 | 写 `latest_animation` |
| `wallpaper.refresh` | 现有 planner | 异步刷新，保持现状 |
| `wallpaper.refresh_static` | debug | 只刷新静态图，走慢任务或独立任务，不阻塞 Dispatcher |
| `whisper` | 原有随机计划 / ambient whisper | 保持慢任务，走 `llm_at_run` |

对应的 definition（全部 `on_demand`、系统保护，ambient/debug 复用）：

| definition | action | 说明 |
|---|---|---|
| `system.window_open` | `window.open` | 从 occurrence payload 取 `app_id`；priority/grace 固定，请求方不能指定 |
| `system.wallpaper_draw` | `wallpaper.draw` | 用 occurrence key 做幂等键；结果随窗口命令发布 |
| `system.ambient_action` | `random.action` | 用于 ambient/debug 的随机动作，不依赖 `system.random_action` 的每日计划开关 |
| `system.ambient_whisper` | `whisper` | `llm_at_run`；手动 whisper 不走这里 |
| `system.wallpaper_refresh_static` | `wallpaper.refresh_static` | debug 专用 |

`system.ambient_action` / `system.ambient_whisper` / `system.wallpaper_refresh_static` 即使由 debug 触发，也只改变 `origin`，不改 definition 的 source 和权限。模型不能编辑或取消这些系统保护 definition 产生的 occurrence。

所有动作执行前都已有 occurrence。Dispatcher 只认 occurrence。

### 7.3 接口

调试用单独入口，**不接受客户端传 source/origin**：

```text
POST /api/debug/events/request
```

请求体示例：

```json
{
  "kind": "window",
  "app_id": "web.example",
  "delay_sec": 5
}
```

规则：

- 服务端根据入口把 `origin` 固定写成 `debug`；
- `kind` 只允许调试白名单：`browse` / `wallpaper` / `random_action` / `window` / `refresh_static`；
- `app_id` 必须在已配置且启用的 App 白名单里；
- `delay_sec` 限制在 0–30 秒；priority / grace / definition / occurrence_key 不允许请求方指定；
- debug 入口不再限制本机访问，也不再要求令牌；局域网内能访问服务的设备都可调用，需要关闭时设置 `debug.enabled=false`；
- 调试请求有 pending 数量上限和频率限制，防止堆积；
- 返回创建的 occurrence 摘要；不直接执行动作。

未来的外部触发入口（如果要做）用独立路径、独立鉴权，不能把当前 debug 入口直接暴露到 `0.0.0.0` 上给任意设备调用。模型调用仍走内部受限工具，不走这个 HTTP 入口。

不再新增“直接执行随机动作”的 API。现有 `/api/wallpapers/draw` 可以保留给兼容/其他调用，但旧随机流程和调试流程不再用它来绕过事件表。

`/api/state` 新增：

```json
"latest_window": {
  "id": "...",
  "app_id": "...",
  "title": "...",
  "payload": {},
  "created_at": 0,
  "ttl_sec": 60
}
```

`/api/state` 的轮询同时上报客户端状态（作为 query 参数或 JSON body，二选一，推荐 query）：

```text
GET /api/state?client_id=...&visible=1&ready=1
```

- `visible` 取 `document.visibilityState === "visible"`；
- 不要求上报焦点/失焦状态，保持旧定时器“页面可见即可”的行为；
- `ready` = 页面可见 + 渲染器/物理空闲 + 未拖动 + 未在发送/等待聊天 + 未打开日程查看器 + 未打开头顶窗口 + 未换背景；
- 服务端把状态和最后轮询时间一起保存；超过 `client_state_ttl_sec` 未轮询的不再算活跃；
- 客户端可以周期上报，也可以只在状态变化时上报，但每次 `/api/state` 都至少带 `visible` 和 `ready`；
- 旧的 `active_clients` 查询保留，用于提醒/问候/夜间等非 ambient 规则；ambient 必须使用可见/ready 门控。

### 7.4 数据与幂等

- `event_occurrences` 新增 `origin` 列：`schedule` / `ambient` / `debug` / `model` / `user`；定义上的 `source` 继续表示归属；
- 迁移：已有行默认 `origin='schedule'`；`_select_occurrence_join`、`schedule_snapshot` 暴露 origin；
- 为 ambient 增加数据库部分唯一索引，保证同时最多一条 pending：
  - `origin='ambient'` 且 `status IN ('planned','ready')`；
  - SQLite 部分唯一索引在代码迁移里创建，而不是只靠 writer 内存判断；
- 同一次请求用 occurrence key 唯一键保证不会重复；
- 调试事件 `origin=debug`，日程视图可标记/折叠；模型不能编辑/取消系统保护定义产生的 ambient/debug 行；
- 事件保留 `definition_id` / `action` / `origin`，方便筛选；
- 现有 `event_occurrences` 的索引、`batch_cap`、清理机制保留，新增 `(origin, status, scheduled_at)` 索引。

---

## 8. 规模：安排得过来吗

用当前默认值算：

- 间隔 25–70 秒，平均约 47.5 秒；
- 24 小时约 1,818 次，16 个活跃小时约 1,212 次；
- 夜间暂停、页面关闭、静音会进一步减少实际数量。

如果全部提前排：

- 一天 1,000–1,800 条；
- `horizon_days=2` 时，额外 2,000–3,600 条未来随机实例；
- 30 天保留约 36,000 条随机实例（还不算其他事件）。

容量上不是问题，SQLite 和批量查询能处理；**问题在语义和界面**：

1. 随机时间提前固定，不再是真正的随机；
2. 用户改概率/间隔时，要重排大量未来实例；
3. 页面没开、静音、夜间时大量事件会 skip，看起来像垃圾记录；
4. 日程视图会被随机流水淹没。

所以方案是：

- **固定/低频事件提前排**；
- **高频 ambient 只写一条、执行后再写下一条**；
- 历史记录保留，用于审计，但日程视图要提供“隐藏 ambient / 只看安排”的过滤；
- 当前 `occurrences_between(..., limit=500)` 在单日上千条时会被截断，需要：
  - 提高 limit 或分页；
  - 增加筛选（`origin` / definition / action）；
  - 默认隐藏 ambient，避免小本本和日程查看器被刷屏。

结论：**执行能安排过来，未来随机时刻不要全部提前安排。**

---

## 9. 风险与边界

- **服务端写事件、客户端显示**：页面关闭后，UI 类事件会按无客户端策略跳过；这和旧前端定时器“没页面就不触发”行为接近。
- **所有设备都打开**：不保证每台设备都打开。发布时在线的客户端都拿到同一个最新命令；只有当时可见/ready/来得及处理的才开，忙碌、隐藏、离线、刷新后、被后续命令覆盖的都不补。自用场景接受这种“错过就错过”。
- **一个窗口**：服务端不掌握每台设备窗口是否关闭；`window_open` 只作为客户端 ready 状态的一部分，最终仍靠客户端宿主队列。服务端只做间隔控制。
- **多标签页**：后台只保留服务端一个 writer，不会重复；每个标签页各自用自己的 `lastWindowId` 去重，不要求两个 tab 同步。
- **客户端状态上报**：`visible` / `ready` 是客户端自报，服务端不能验证真实锁屏、遮挡或用户注意力；`ready` 的计算必须集中在宿主一处，避免各动作各写一套。浏览器后台节流时“可见”状态可能滞后，第一版接受这个误差。
- **窗口命令**：只保留最新值；不保证离线和忙碌设备补开，不做跨设备 ack，不做历史队列。多个命令间隔太近时会丢掉前面的；刷新页面/新开 tab 会跳过当时已有的窗口。要“必达”就要引入服务端队列和 ack，本项目不做。
- **origin/部分唯一索引**：是数据库迁移，旧库需要确认没有残留 pending ambient；迁移失败要能回滚，不能先写一半。
- **iframe 网页**：配置上任意 URL 都接受，也不再设 sandbox/白名单；但很多网站会通过 `X-Frame-Options` / CSP 拒绝嵌入，这种浏览器级限制无法由我们放开；此类网站只能用完整浏览器引擎。
- **自动播放**：浏览器可能拦截；接受点击播放。
- **调试无客户端**：调试按钮在客户端上，点击时通常有活跃客户端；如果服务端没有活跃客户端，窗口类事件会跳过。
- **聊天/点击**：不写事件表，直接走执行/表现层；夜间打扰回复也改为同步，只有静音改排继续走日程。这个决定改变了旧日程方案，需要同步更新旧方案和实现。
- **旧 `whisper` 循环**：若本次不迁，它仍是一个直接执行旁路；建议一并纳入。
- **调试入口安全**：服务默认监听 `0.0.0.0`，按后续要求 debug 入口已对本机/局域网开放且不使用令牌；局域网内能访问服务的设备都能触发宠物动作。这是用户明确选择，对外网暴露服务前应关闭 `debug.enabled` 或加网络层访问控制。
- **模型技能**：模型可用于创建提醒/固定消息；不建议开放“随意开网页窗口”给模型，配置网页应由用户配置。

---

## 10. 实施顺序

### P0：方案确认

- 本轮已按“自用、多客户端/tab 不严格、错过就错过、不做高并发设计”拍板，不再等待这些点确认：
  1. 删除前端旧定时器，改为服务端 ambient 链式调度；
  2. 高频随机只保留一条 pending，不提前铺满未来；
  3. 聊天/点击/拖动等即时交互不写入日程表；
  4. ambient 只要**任意一个可见 ready 客户端**就触发，不要求所有客户端 ready；
  5. 窗口/动画按 `latest_*` 最新值处理，不做 window feed、ack、离线补发，错过就错过；
  6. 夜间打扰回复同步执行，只有静音改排继续走事件。
- 代码先不动，等你说开始。

### P1：服务端统一入口

- 抽出统一 `ActionExecutor`，定时和即时路径共用同一份动作实现；
- 先出迁移清单：哪些直接路径收口、哪些保持即时、哪些只是前端表现（尤其 `service.whisper()`、夜间 disturb、`/api/wallpapers/draw`）；
- `event_occurrences` 迁移：新增 `origin` 列、回填、索引、ambient 部分唯一索引；
- 新增 `request_event` 和 `POST /api/debug/events/request`（origin 由服务端写，不限制本机/不使用令牌）；
- 新增服务端 ambient 链式调度；
- 客户端 `/api/state` 上报 `visible` / `ready`，服务端保存状态；
- 删除/停用前端旧执行定时器；
- 调试按钮改为请求事件；
- 新增 `window.open` / `wallpaper.draw` 动作的 Dispatcher 执行；
- `wallpaper.draw` 用 occurrence key 做幂等；命令携带结果；
- 改为 `latest_window` 最新值：不做 window feed/seq/epoch/ack/补发；
- 旧 `whisper` 循环改为请求事件；手动 whisper / 聊天 / 点击保持即时；
- 单测覆盖：origin 迁移、唯一键、去重、可见/ready 门控、夜间/静音/无客户端、空位查找、ambient 链终态后接续、重启恢复、`latest_window` id 去重、壁纸幂等。

### P2：前端头顶窗口宿主

- 新增 `HeadWindowHost` + App 注册；
- 迁移日程本和壁纸抽奖到宿主；
- 增加一个/多个配置网页 iframe；
- 一个窗口、最多一条待打开、TTL、缩放、拖动跟随；
- 自动播放失败时点击播放；
- 现有抽奖、开心动画、日程本行为回归。

### P3：视图和清理

- 日程查看器和小本本过滤/折叠 ambient；
- 调整 `occurrences_between` 的 limit / 分页；
- 文档和配置示例；
- 回归测试和 Headless Chrome 验证。

### 本轮不做

- 为拒绝嵌入的网站提供完整浏览器引擎；
- 多窗口；
- 服务端 ack 窗口状态；
- 真正的游戏、音乐、视频内容（先把宿主和 iframe/media 入口留好）；
- 模型自由创建窗口；
- 让聊天/点击回复进日程表。

---

## 11. 验收

- 每个自主动作在 `event_occurrences` 都有一条记录，且 `origin` 能区分 schedule/ambient/debug/model/user；
- 动作实现只集中在 ActionExecutor；定时路径由 Dispatcher 调用，即时路径由请求处理器调用；
- 聊天/点击/拖动不写 occurrence；夜间打扰回复同步执行；静音改排仍走事件；
- 调试按钮点击后 5 秒执行，记录 `origin=debug`，不是浏览器直接调用；
- 两个标签页同时打开时，不会出现两份随机动作；
- 关闭所有页面后，不再生成本次 ambient 动作；
- 只要有一个可见 ready 客户端，ambient 就触发；忙碌/隐藏客户端自己跳过，不要求所有客户端 ready；
- 隐藏页面不参与门控；刷新/隐藏再恢复不重放旧窗口；
- 同一时间最多一条 pending ambient，由 DB 部分唯一索引保证；重启后链条能恢复；
- 固定事件、提醒和 ambient 在时间上不硬撞；
- 服务端 wallpaper.draw 只抽一次，所有客户端显示同一结果；命令携带结果，客户端不重读 current；
- 同一时刻每台设备只有一个头顶窗口；
- 配置网页能显示，任意 URL 可配置，iframe 不设 sandbox/白名单；超出视口会缩小，对方拒绝嵌入时有提示；
- 夜间、静音、无客户端都按事件策略跳过并留下原因；
- 一天上千条历史记录下，due 查询和小本本/日程查看器可用。

---

## 12. 我的建议

我建议按方案 A 实施：**服务端一个 ambient 链式调度，所有自主动作先写事件，再由唯一的 Dispatcher 调度、ActionExecutor 执行；前端只显示。**

这不是为了“多写一层”，而是因为旧前端定时器留在浏览器里时，多端会各自写事件，永远无法真正做到一个触发点。把它搬到服务端后，随机间隔、权重、可见/ready 门控、夜间/静音门都在同一处；旧定时器的“页面可见、桌宠空闲、不拖动、不聊天、不换背景”条件由客户端状态上报承接。

按这轮答复再简化：**多客户端/tab 不做强同步，ambient 只要任意一个可见 ready 就触发，窗口只保留最新值，错过就错过，不做 feed/ack/补发，不做高并发设计。** 代码等你说开始再动。
