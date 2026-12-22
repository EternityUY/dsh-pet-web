# 素材来源与许可

本项目 `assets/` 下的角色形象、Live2D/动画帧、字体、音效、logo 与表情图，来自：

- 项目：**dsh-pet**
- 地址：<https://github.com/PC2005-cloud/dsh-pet>
- 作者：PC2005-cloud 及原素材作者

原项目 README 明确说明：

> 许可：代码 MIT；素材禁止商用；二创在公开渠道须署名。

因此：

1. **代码**：本项目代码可沿用 MIT；`LICENSE` 保留原项目的 MIT 版权声明。
2. **素材**：仅限个人、非商业使用；禁止出售、付费分发、商业产品集成。
3. **署名**：公开分享、二创、直播/视频展示时，请保留并展示上面的 dsh-pet 仓库链接。
4. 原项目若标注 CC BY-NC-SA 4.0，则以该许可为准：署名、非商业、相同方式共享。

如果你要商用，请先联系素材原作者取得授权，或替换成你有权使用的角色素材。

本项目的 `assets/mov/` 是从同一套 dsh-pet 素材转出的 HEVC alpha 版本，用于 iPhone/iPad/Safari；许可同上。

`assets/memes/packs/maid/` 下的 27 张表情图和 `pack.json` 清单来自 dsh-pet 的 `assets/memes/`；许可同上。其他本地表情模块（如果存在且未随仓库提交）不在本声明覆盖范围内，公开或商用前请自行确认授权。

## SenseVoice 语音模型

`models/sensevoice/` 下是 SenseVoiceSmall 的 ONNX 转换模型和词表，来自：

- 项目：**FunAudioLLM / SenseVoice**，经由 **FunASR / sherpa-onnx** 转换
- 地址：<https://github.com/FunAudioLLM/SenseVoice>
- 上游许可：<https://github.com/modelscope/FunASR?tab=readme-ov-file#license>

模型版权和许可归上游作者，使用前请阅读 `models/sensevoice/LICENSE` 和上游许可；如要商用，请自行确认或取得授权。

## audioMotion-analyzer

`web/vendor/audioMotion-analyzer/` 下是 **audioMotion-analyzer 4.5.4** 的浏览器 ES module 构建，用于头顶音乐频谱窗口：

- 上游：<https://github.com/hvianna/audioMotion-analyzer>
- 许可：**AGPL-3.0-or-later**
- 许可全文：`web/vendor/audioMotion-analyzer/LICENSE`
- 说明：`web/vendor/audioMotion-analyzer/README.md`

它是本项目唯一使用 AGPL 的第三方代码。引用它的 `web/music-visualizer/index.html` 频谱页面也按 AGPL-3.0-or-later 分发；本项目其余自有代码仍按 MIT 授权。若你要闭源分发或商业集成，请先确认 AGPL 义务，或把频谱实现替换为自写的 Web Audio + Canvas 方案。
