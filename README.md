# 丝滑猫猫光标 · CatCursor Smooth

<p align="center">
  <img src="docs/dot_colors_preview.png" width="760" alt="激光点颜色预览：红、橙、黄、翠绿、青、蓝、紫、粉">
</p>

一只住在 Windows 系统托盘里、追着激光红点跑的猫猫光标。

在 [SpaceX-Vision/CatCursor](https://github.com/SpaceX-Vision/CatCursor) 的原版猫猫美术与动画之上，用 **Node(V8) 跑原版 `cat.js` / `yarn.js` → Canvas 2D 指令桥 → Qt QPainter → 分层透明窗口** 重写了渲染管线：没有 WebView2 / Chromium，常驻内存约 200 MB、稳定 120 fps，鼠标停下时猫会坐下勾红点、扭头看你、再趴下睡着。

> 版本：**2.9.1228** · 平台：Windows 10 2004+ / Windows 11 x64 · 许可：MIT（见文末致谢）

## 功能

### 猫猫

- **8 个品种**：黑猫、橘猫、狸花猫、美短银虎斑、英短蓝猫、白猫、暹罗猫、金渐层（在 `coats.js` 里基于原版色板注册，保留原版画风）。
- **三档大小**：小 / 中 / 大（55 / 78 / 116）。
- **5 种手感**：匀速丝滑、柔顺跟手、原版扑跃、悠闲漫步、树懒散步（`smooth.js` 只调 `CatController.TUNE`，不改原版动作）。
- **帧率**：60 / 90 / 120 / 144 / 240 可选。
- **多屏支持**：覆盖层与坐标系统一整块虚拟桌面（所有显示器），猫猫和激光点可以跨屏自由跑动；副屏在主屏左侧或上方（负坐标）也能正常工作。
- **闲置仪式**：鼠标停稳后猫坐下 → 右爪勾两下红点 → 坐一会儿 → 扭头看玩家 → 趴下睡觉；动鼠标即醒。拖动时毛线球在猫爪上，松手甩出后猫猫会追着毛线球跑出去；毛线球滚动消隐后，猫再跑回鼠标旁。
- **激光点颜色**：红（原版）/ 橙 / 黄 / 翠绿 / 青 / 蓝 / 紫 / 粉 8 个预设，或「自定义颜色…」任意取色（系统取色器）。红点中心即点击热点。
- 双击托盘图标可暂停并恢复系统箭头；退出/异常退出都会还原系统指针（带看门狗进程自动重启渲染 worker）。

### 游戏模式

当检测到前台是游戏时自动生效，托盘菜单「游戏模式」三选一（默认 **关闭**）：

| 选项 | 游戏期间 | 退出游戏后 |
|---|---|---|
| 关闭 | 维持原样 | — |
| 猫猫神隐 | 隐藏覆盖层、停止渲染、恢复系统指针 | 自动恢复猫猫光标 |
| 猫猫睡大觉 | 切回游戏时猫从当前位置以稳定跑步速度跑到屏幕右下角（或上次拖到的位置），到达后坐下→趴下→睡着（不再瞬移）；鼠标按住睡猫可拖到任意位置并记住落点 | 猫在睡着的位置醒来，再以同样的稳定速度跑到鼠标旁（不再瞬移），然后自动回到追鼠标模式 |

> 睡大觉的跑位（去睡位 / 醒来到鼠标）速度按时间计算（约 620 像素/秒），与「帧率」设置无关：60～240 帧跑完同样距离耗时相同，帧率越高只是每帧步进更细更顺滑。跑位和拖拽睡猫期间会自动使用你所选的目标帧率；只有静睡时才降到 30 帧省电。

> 游戏中若鼠标被锁定/隐藏（如鸣潮探索时需按住 `Alt` 呼出光标），先按住游戏的「显示鼠标」键把指针移到睡猫身上，再按住左键拖动即可；游戏以管理员权限运行（高完整性进程）时同样有效——拖拽靠猫身上的命中窗口接收按下/松开消息，不依赖会被 UIPI 拦截的全局按键轮询。

**识别范围（「只要是游戏都生效」）**：`game_detect.py` 被动只读判定四路取或——可执行名（已知游戏/模拟器、`-Win64-Shipping.exe` / `-Shipping.exe` 结尾）、完整路径（`steamapps\common`、`Epic Games`、`GOG Games`、`XboxGames`、`WindowsApps`、`Games\` 等）、父进程链上的游戏启动器（Steam / Epic / WeGame / Battle.net 等，最多上溯 8 层）、以及兜底「前台窗口覆盖整个显示器且不是浏览器/播放器/资源管理器」。窗口化游戏、启动器启动的游戏、模拟器和没见过的独立游戏都能命中。

**对外挂友好**：不挂钩子、不注入、不读写游戏内存、不改游戏窗口样式、不模拟键鼠、不弹通知；只用 `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)` + `QueryFullProcessImageNameW` 读进程路径、Toolhelp 快照读进程表和公开窗口 API，300 ms 轮询并缓存。

## 快速开始

### 直接运行（从源码）

要求：Windows x64、Python 3.10+（3.13 实测）、Node.js 18+（22 实测）、`PyQt6`。

```bat
pip install PyQt6 numpy psutil
python host.py
```

`host.py` 会通过 `node_bridge.js` 启动一个隐藏的 Node 子进程运行原版猫猫代码；`orjson` 是可选加速（没装则用标准库 json）。也可以运行 `python host.py --no-hide` 关闭全屏覆盖层做调试。

打包版（单文件夹免安装）：

```bat
pip install pyinstaller
build.bat
:: 产物在 release32\CatCursorSmooth\，自带 node.exe，双击 CatCursorSmooth.exe 即可
```

### 托盘菜单

```
丝滑猫猫光标 v2.9.1228
猫猫品种        ▸ 黑猫 / 橘猫 / 狸花猫 / 美短银虎斑 / 英短蓝猫 / 白猫 / 暹罗猫 / 金渐层
小 / 中 / 大
匀速丝滑 / 柔顺跟手 / 原版扑跃 / 悠闲漫步 / 树懒散步
帧率            ▸ 60 / 90 / 120 / 144 / 240 帧
激光点颜色      ▸ 红 / 橙 / 黄 / 翠绿 / 青 / 蓝 / 紫 / 粉 / 自定义颜色…
游戏模式        ▸ 关闭 / 猫猫神隐 / 猫猫睡大觉
开机自启
暂停/恢复
恢复系统指针
退出
```

### 配置文件

`%LOCALAPPDATA%\CatCursorSmooth\settings.json`（可用环境变量 `CATSMOOTH_DATA` 改目录）：

```json
{
  "coat": "silver",
  "size": 78,
  "preset": "smooth",
  "fps": 120,
  "game_mode": "nap",
  "nap_x": 2462,
  "nap_y": 1331,
  "dot_color": "#00d26a"
}
```

| 字段 | 取值 |
|---|---|
| `coat` | `black` `orange` `tabby` `silver` `blue` `white` `siamese` `golden` |
| `size` | `55` `78` `116` |
| `preset` | `smooth` `balanced` `original` `leisurely` `lazy` |
| `fps` | `60` `90` `120` `144` `240` |
| `game_mode` | `off` `hide` `nap` |
| `nap_x` / `nap_y` | 睡大觉记住的落点（屏幕像素） |
| `dot_color` | 任意 `#rrggbb`，默认 `#ff0000` |

## 项目结构

| 文件 | 作用 |
|---|---|
| `host.py` | 托盘应用主体：菜单/设置、主循环、游戏模式状态机、睡大觉拖拽、激光光标图标生成与换色 |
| `engine.py` | 渲染 worker 管理：Node 子进程协议（流水线写帧 / 读帧）、`start_nap` / `end_nap` / `queue_command` |
| `node_bridge.js` | Node 侧运行时：伪装 DOM/Canvas 2D，调用原版 `cat.js` / `yarn.js` + 扩展层，输出紧凑帧数据与多边形哈希缓存 |
| `driver.js` | 驱动扩展：运动学手感、闲置仪式（坐/勾爪/看玩家/睡觉）、睡大觉模式（跑位/拖拽偏移）、毛线球追逐与回位 |
| `smooth.js` / `coats.js` | 手感参数覆盖、额外毛色注册 |
| `canvas_bridge.py` | Canvas 2D 指令 → QPainter 回放（含多边形指令缓存） |
| `overlay.py` | Win32 分层透明覆盖层（静止全屏 + 脏区提交 `UpdateLayeredWindowIndirect`）与 `HitWindow`（睡猫拖拽命中窗） |
| `win32_cursor.py` | 系统指针替换/还原、鼠标钩子、低分辨率定时器、看门狗 |
| `multimonitor_patch.py` | 多屏支持：把覆盖层、命中窗、指针与鼠标事件统一到虚拟桌面坐标系 |
| `game_detect.py` | 纯只读的「前台是不是游戏」检测器 |
| `cat.js` / `yarn.js` / `app.ico` | 原版 CatCursor 美术与物理（MIT，来自上游） |
| `build.bat` / `version_info.txt` | PyInstaller 打包脚本与 Windows 版本资源 |

## 测试

```bat
python selftest.py        :: 自检：渲染管线、5 种手感、仪式、毛线球追逐回位、换装、游戏识别、游戏模式、激光点颜色（不碰真实系统指针）
python ball_e2e.py        :: 毛线球扔出后独立图层绘制与淡出
python game_e2e.py        :: 游戏模式集成测试（开发版 host.py）
python game_e2e.py --exe  :: 同上，针对打包版 CatCursorSmooth-Fixed\CatCursorSmooth.exe
python exe_e2e.py         :: 打包版端到端：120fps、零残影、单实例、自动重启、退出还原指针
```

`exe_e2e.py` / `game_e2e.py` 会移动鼠标、抢占前台并截图，建议不要在玩游戏时运行。

## 致谢与许可

- 原版美术、骨骼动画、毛线球物理与 `cat.js` / `yarn.js` 来自 [SpaceX-Vision/CatCursor](https://github.com/SpaceX-Vision/CatCursor)，MIT License，Copyright (c) 2026 CatCursor contributors。
- 本项目为独立重写的 Windows 增强版（渲染管线、托盘、手感、闲置仪式、游戏模式、激光点换色等），同样以 MIT License 发布，详见 [LICENSE](LICENSE)。
