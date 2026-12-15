# 魔兽世界战场排队提示工具

支持魔兽世界最小化的时候在战场排队可以进入的时候进行系统弹窗和声音提示。

![主窗口](docs/screenshots/main.png)

![排队成功提醒](docs/screenshots/alert.png)

## 功能特性

- **后台监测**：捕获 Windows 的窗口闪烁事件（`HSHELL_FLASH`），魔兽最小化或切到后台时也能感知到“排到了”。
- **弹窗 + 响铃**：弹出置顶的“排队成功提醒”窗口，同时循环播放提示音；弹窗不抢键盘焦点，不影响当前操作。
- **自定义提示音乐**：托盘右键 →【设置提示音乐】，可选择 `wav / mp3` 等音频文件替换默认提示音。
- **托盘常驻**：主窗口点击【开始监测】后自动隐藏到系统托盘，托盘图标可重新打开主窗口。
- **绿色便携**：自带 Windows 64 位便携 Python 运行时（`wow_queue_alert/runtime/`），目标电脑**不需要安装 Python**，整个目录拷走即用。
- **零第三方依赖**：纯 Python 标准库 + Win32 API（ctypes 调用），无需 `pip install`。
- **自带自测**：`--selftest` 自动跑完整流程（弹窗、按钮、声音开关、重排恢复、确定停止、设置/关于等）。

## 使用方法

1. 下载或克隆本仓库，**保留完整目录结构**（尤其要带上 `wow_queue_alert/runtime/`）。
2. 双击 `wow_queue_alert\run_alert.bat` 启动（无黑框）。
3. 在主窗口点击【开始监测】，程序自动最小化到系统托盘，开始等待战场排入。
4. 把魔兽世界最小化或切到后台，正常排战场。排到战场时：
   - 屏幕弹出置顶的“排队成功提醒”窗口；
   - 循环播放提示音。
5. 弹窗上的按钮：

   | 按钮 | 行为 |
   | --- | --- |
   | **【确定】** | 停止提示音 → 关闭弹窗 → 程序缩到托盘并**停止提醒和监测**；需要再次使用时打开主窗口点【开始监测】 |
   | **【重排】** | 停止提示音 → 关闭弹窗 → 继续监测（等魔兽停止闪烁约 5 秒后自动恢复，避免残余闪烁事件重复弹窗） |

6. 系统托盘图标：
   - **左键**：显示主窗口；
   - **右键菜单**：显示主窗口 / 设置提示音乐 / 关于 / 退出。
7. 退出程序：主窗口【退出】按钮，或托盘右键【退出】。

需要看运行日志排查问题时，双击 `wow_queue_alert\run_alert_debug.bat`（带控制台输出和暂停）。

## 设置提示音乐

1. 右键托盘图标 →【设置提示音乐】；
2. 在弹出的文件选择框中选择音频文件，支持 `wav / mp3 / wma / m4a / aac / ogg`；
3. 程序会先检查文件能否播放，可用则复制到程序目录并保存设置：
   - 音频副本：`wow_queue_alert\alarm_custom.<扩展名>`
   - 设置文件：`wow_queue_alert\settings.json`（只记录文件名，不记录绝对路径，方便整个目录拷贝到别的电脑）
   - 重启后自动加载自定义提示音；如果文件丢失或无法解码，会自动回退到默认的 `alarm.wav`。
4. **恢复默认提示音**：再次打开【设置提示音乐】，选择程序自带的 `wow_queue_alert\alarm.wav` 即可。

说明：

- `wav` 使用 Windows 自带 `winsound` 循环播放；`mp3` 等格式使用 Windows 自带的 MCI 解码器循环播放（已用真实 mp3 验证）。
- `wma / m4a / aac / ogg` 能否播放取决于目标电脑上 Windows 解码器的支持情况；选择文件时程序会当场试开校验，不能播放会提示原因并保留原来的提示音。
- 提醒正在响铃时更换提示音，会先停掉当前声音，再立即用新的音频继续播放。

## 目录结构

```text
.
├── README.md                      # 项目说明（本文件）
├── LICENSE                        # MIT 许可证
├── .gitignore
├── docs/
│   └── screenshots/               # README 用截图
└── wow_queue_alert/               # 程序目录，整个目录拷走即可运行
    ├── run_alert.bat              # 启动脚本（优先使用自带 runtime）
    ├── run_alert_debug.bat        # 调试启动（带控制台日志）
    ├── wow_queue_alert.py         # 主程序（单文件，纯标准库）
    ├── alarm.wav                  # 默认提示音
    ├── 使用说明.txt               # 简明使用说明
    └── runtime/                   # 便携 Python 3.13.12 嵌入式运行时（64 位）
```

运行后会在 `wow_queue_alert/` 下按需生成：`settings.json`（自定义提示音设置）、`alarm_custom.*`（自定义提示音副本）、`selftest_*.bmp`（自测截图），均已在 `.gitignore` 中排除。

## 工作原理

- 魔兽最小化时排到战场，会调用 `FlashWindowEx` 请求任务栏闪烁；Windows 随后向注册了 shell hook 的窗口广播 `HSHELL_FLASH` 消息。
- 本工具通过 `RegisterShellHookWindow` 捕获该消息，仅读取窗口类名、标题、进程名来确认闪烁来源是魔兽窗口（`Wow*.exe` / 窗口类名 `GxWindow*` / 标题含“魔兽世界”或“World of Warcraft”）。
- 确认后弹出置顶提醒窗口（`WS_EX_NOACTIVATE`，不抢键盘焦点），并循环播放提示音。
- 关闭弹窗后进入静默等待，魔兽安静 5 秒后才重新进入监测状态，避免残余闪烁事件导致重复弹窗。
- 单实例运行：重复启动会提示程序已在运行。
- **不读取游戏内存，不注入、不修改游戏，不干扰游戏进程。**

## 关于

```text
作者：本工具由魔兽世界无限PVP-风舞叶 飘零制作
抖音：上山吃老虎
声明：本程序功能由windows操作系统自身事件进行提醒，不读取游戏内存，不干扰游戏进程，不是外挂。
```

## 系统要求

- Windows 10 / 11（64 位）
- 不需要安装 Python（已自带 `runtime/`），不需要管理员权限
- 如果删除了 `runtime/`，本机装有 Python 3 时也可运行 `run_alert_debug.bat` 或 `python wow_queue_alert.py`

## 自测

```bat
cd wow_queue_alert
run_alert_debug.bat --selftest
```

- 默认静音，并在独立隐藏桌面运行，不会打扰当前桌面；结束输出 `SELFTEST ALL PASS`。
- 如需连同系统对话框（【关于】弹窗、【设置提示音乐】文件选择框）一起在当前桌面实测：

```bat
set WQA_SELFTEST_VISIBLE=1
run_alert_debug.bat --selftest
```

- 自测覆盖：初始状态、未开始不触发、开始监测自动隐藏、触发提醒弹窗与提示音、弹窗不抢焦点、重排恢复、确定停止、再次开始、关于文案与弹窗、设置文件框、自定义 wav 提示音替换与持久化、非法文件拒绝、恢复默认等。
- 自测临时写入的 `settings.json` / `alarm_custom.*` 会在结束时还原，不会破坏已有设置。

## 常见问题

- **双击 `run_alert.bat` 没反应？** 确认 `wow_queue_alert\runtime\` 完整存在；不要只单独拷走 bat 文件。
- **没有声音？** 检查系统音量和静音状态；若使用自定义音频，换 `wav` 或 `mp3` 再试（部分格式依赖系统解码器）。
- **系统提示安全警告？** 程序由 bat 脚本调用未签名的便携 Python 运行，可能触发 SmartScreen 或杀毒软件误报；源码全部公开在本仓库，可自行审阅。
- **能同时开两个吗？** 不能，程序只允许单实例运行。
- **弹窗会抢走键盘焦点吗？** 不会，弹窗使用 `WS_EX_NOACTIVATE` 置顶显示。

## 第三方组件

- 便携运行时：Python 3.13.12 Windows embeddable package (64-bit)，来自 python.org，遵循 Python Software Foundation License（见 `wow_queue_alert/runtime/LICENSE.txt`）。
- 其余仅使用 Windows 系统 API（`user32 / gdi32 / kernel32 / shell32 / comdlg32 / winmm`）及 Python 标准库，无第三方 Python 包。

## 许可证

本项目基于 [MIT License](LICENSE) 开源，Copyright (c) 2026 上山吃老虎。
