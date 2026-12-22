# 本地音乐与视频

把要随机展示的音乐或视频直接放在这个目录，`headwindow.auto_media` 默认开启，会自动发现并加入调试下拉框和随机池。

仓库自带的演示文件：

- `retro-theme.wav`：8 秒芯片音乐，已配置为 `demo-music`
- `retro-pong-demo.webm`：6 秒复古乒乓录像，已配置为 `demo-video`

## 推荐格式

- 音乐：`.mp3`、`.m4a`、`.ogg`、`.wav`
- 视频：`.mp4`（H.264/AAC，兼容性最好）、`.webm`（VP9/Opus）

## 显式配置（可选）

自动发现已经够用；需要自定义标题、尺寸或权重时再在 `config.json` 的 `headwindow.apps` 里添加条目。显式配置优先于自动发现，同一个文件不会重复出现。

```json
{
  "id": "local-music-demo",
  "title": "本地音乐",
  "kind": "music",
  "source": "content/media/demo.mp3",
  "width": 300,
  "height": 120,
  "weight": 1,
  "enabled": true,
  "visualizer": true
}
```

```json
{
  "id": "local-video-demo",
  "title": "本地视频",
  "kind": "video",
  "source": "content/media/demo.mp4",
  "width": 420,
  "height": 260,
  "weight": 1,
  "enabled": true
}
```

- 自动发现的 App id 形如 `local-media:歌.mp3`，子目录也会扫描。
- 音乐 App 默认会显示频谱窗口（`visualizer: true`），不显示播放条；想保留普通 `<audio controls>`，在显式配置里加 `"visualizer": false`。
- 文件名和路径会经过 `/api/headwindow/local/...`，只开放 `assets/`、`content/`、`web/`。
- 也可以把 `source` 换成 `https://...` 远程链接；频谱需要对方允许 CORS，否则会自动降级成普通播放器。
- 多个音乐/视频就配置多个 App，`weight` 控制随机权重；想让某个只出现在调试面板，可把 `weight` 设为 `0`。
- 带声音的自动播放可能被浏览器拦截：音乐被拦截时频谱中央会显示“点击播放”小按钮；视频会尝试降级到静音自动播放。
