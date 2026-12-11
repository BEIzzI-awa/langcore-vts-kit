# langcore-vts-kit

把 [LangCore Live2D Studio](https://github.com/Misakago/langcore-live2d-studio) 导出的角色包，转成 VTube Studio 能直接加载的 Live2D 模型。整条流程是脚本，设计成交给用户自己的 AI 编程助手（Claude Code、Codex 等）来跑。

Turns a character package exported from [LangCore Live2D Studio](https://github.com/Misakago/langcore-live2d-studio) into a Live2D model folder that VTube Studio loads. The whole route is scripted and meant to be run by the user's own AI coding assistant. English summary at the end.

## 怎么用

1. 在工作室的「图层」页点「导出到 VTS」，下载 zip 并解压。
2. 在解压出来的文件夹里打开你的 AI 编程助手，把导出后弹窗里那段话发给它。
3. AI 会运行包里的 `get-vts-kit.py`，把本仓库的发布包下载到 `vts-kit/`，然后按 [`vts-kit/AGENTS.md`](vts-kit/AGENTS.md) 做完剩下的事。

也可以自己动手，在角色包的文件夹里：

```
python get-vts-kit.py                    下载本工具到 vts-kit/
python vts-kit/setup.py                  只检查，列出缺什么
python vts-kit/setup.py --install        下载并装齐缺的组件
python vts-kit/convert.py --name 模型名   转换，结果在 vts-build/run-NN/
python vts-kit/install.py                看过检查图之后，复制进 VTube Studio
```

## 要求

- Windows。PSD2Live 的进程管理和 VTube Studio 的路径查找都是按 Windows 写的，其他系统不能用。
- Python 3.9 或更新。
- 能联网（首次要下载组件）。

## 它会下载什么

`setup.py --install` 把下面这些放进 `~/.langcore-vts-kit`（可用环境变量 `VTS_KIT_TOOLS` 改位置），不动系统设置，不需要管理员权限。删掉那个文件夹就全部移除。本仓库里不含其中任何一样。

| 组件 | 来源 | 许可 | 大小 | 校验 |
|---|---|---|---|---|
| PSD2Live 3.8.2 | [tsunehimatoi/psd2live 的发布页](https://github.com/tsunehimatoi/psd2live/releases/tag/v3.8.2) | GPL-3.0 | 约 150 MB | SHA-256 |
| Node.js 22.24.0 便携版（系统里已有 Node 就不下） | nodejs.org | MIT | 约 34 MB | SHA-256 |
| Live2D Cubism Core | Live2D 官方地址 `cubism.live2d.com` | [Live2D 专有软件许可](https://www.live2d.com/eula/live2d-proprietary-software-license-agreement_en.html) | 约 200 KB | 无（Live2D 会原地更新这个文件） |
| PixiJS 6.5.10、pixi-live2d-display 0.4.0 | jsDelivr（npm） | MIT | 约 570 KB | SHA-256 |
| Python 包 pillow、numpy、playwright | pypi.org | 各自的开源许可 | 视环境 | pip |

PSD2Live 是作为独立程序启动的，脚本通过它自带的 MCP 接口和它自带的客户端（`mcp_proxy.py`）操作它。Cubism Core 只在用户本机用来读导出的 `.moc3` 做检查和出检查图。

## 流程

`convert.py` 一条命令做完：

1. PSD2Live：导入 PSD → 按部件 ID 打标签（`lib/studio_tags.py`）→ 生成绑定 → 固化 → 改成普通 ID → 处理嘟嘴图层 → 导出。
2. 给图集的透明边缘补颜色，防止转头时露黑边。
3. 用 Cubism Core 读出导出模型每个参数的范围和实际效果。
4. 组装模型文件夹：把工作室的表情换算成这个模型的参数，写热键（数字键 1–7 是表情，8 清除），改模型名。
5. 检查：文件和引用是否齐全；开关图层是否只跟自己的参数走、转头时是否跟得住。
6. 用成品文件渲染每个表情的检查图。
7. 写报告：每一步是通过、注意、失败还是跳过，以及还要人确认什么。

自动检查通过不等于模型好看。检查图要有人看，摄像头面捕、口型同步、热键要在 VTube Studio 里实机确认。给 AI 的完整规则在 [`vts-kit/AGENTS.md`](vts-kit/AGENTS.md)。

## 验证到什么程度

- 工作室的默认角色（47 层）完整跑通：自动检查全过，成品在 VTube Studio 里加载成功，7 个表情用数字键逐个试过。
- 没跑过：`setup.py --install` 的真实下载（地址、大小、校验值取自各发布方的元数据）；带默认隐藏道具的角色；贴图是画布整数倍的角色。归类规则能覆盖这些角色的部件名，但道具开关、按分组猜标签这几条分支没有实际执行过。
- 没确认过：VTube Studio 里的摄像头面捕、口型同步、动作热键。

遇到问题请开 Issue，附上 `vts-build/run-NN/convert.log` 和 `转换报告.md`。

## 发新版

1. 改 `vts-kit/` 里的文件，更新 `vts-kit/VERSION`。
2. `python tools/build_release.py`，得到 `dist/langcore-vts-kit-<版本>.zip` 和它的 SHA-256。
3. 打标签 `v<版本>`，建发布并上传这个 zip。
4. 给工作室提一个 PR，改 `src/export/vtsKit/get-vts-kit.py` 里的版本号和 SHA-256。

工作室导出包的数据格式（`parts.json` 等）和这里的脚本是配套的，所以导出包固定下载某一个版本，而不是总取最新。

## 许可

本仓库的脚本和文档按 [MIT](LICENSE) 许可。下载的第三方组件各按自己的许可，见上表。本项目与 Live2D Inc.、VTube Studio、PSD2Live 没有隶属或背书关系。

---

## English summary

**What it is.** Scripts that take a LangCore Live2D Studio export package (layered PSD, `parts.json`, `parameters.json`, expressions) and produce a VTube Studio model folder, by driving [PSD2Live](https://github.com/tsunehimatoi/psd2live) over its MCP bridge. The rules for the AI that runs them are in [`vts-kit/AGENTS.md`](vts-kit/AGENTS.md) (Chinese).

**Use.** In the unzipped export folder: `python get-vts-kit.py` (fetches this kit), `python vts-kit/setup.py` (check), `python vts-kit/setup.py --install` (download missing components), `python vts-kit/convert.py --name NAME` (convert; output in `vts-build/run-NN/`), `python vts-kit/install.py` (copy into VTube Studio after a person has looked at the check images).

**Requirements.** Windows only, Python 3.9+, network access for the first run.

**Downloads.** PSD2Live 3.8.2 (GPL-3.0, GitHub release, SHA-256 pinned), portable Node.js if none is installed, Live2D Cubism Core from Live2D's own URL (proprietary licence, not redistributed here), PixiJS and pixi-live2d-display from npm via jsDelivr, three Python packages. Everything goes into `~/.langcore-vts-kit`; nothing is installed system-wide.

**Verified.** The studio's default character end to end, including loading in VTube Studio and its seven expression hotkeys. **Not run:** the real `--install` downloads, characters with hidden props, characters with textures at a multiple of the canvas, and camera tracking / lip sync / motion hotkeys in VTube Studio.

**Licence.** MIT for this repository. Third-party components keep their own licences. Not affiliated with or endorsed by Live2D Inc., VTube Studio or PSD2Live.
