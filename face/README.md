# AureliaFace · 机器人脸部屏程序

一个 800×800 的小屏脸部渲染程序。一张静态脸 + 程序化表情动画 + 打字机字幕。
纯 C#（WinForms），单个 exe，无任何第三方依赖。

![预览](preview.png)

---

## 一、它是什么

一块 9cm 见方的方屏（800×800，HDMI），贴在机器人脸上当"脸"。
程序做的事：

- 找到那块屏，把脸铺上去，常驻置顶
- 让脸会眨眼（随机间隔，偶尔连眨两下）
- 按外部指令切换表情（思考、落子、赢、输……）
- 按外部指令"说话"：底部出现打字机字幕，说完自己淡出

**没有网络、没有 IPC、没有依赖**。所有交互都通过两个文本文件。

---

## 二、快速开始

1. 把整个文件夹放到**任意位置**（路径别带特殊字符就行，程序自己认所在目录）
2. 双击 `FaceApp.exe`
3. 把状态名写进 `face_cmd.txt`（例如 `thinking`）
4. 把一句话写进 `face_say.txt`（例如 `这一格我下中间。`）

程序每 96ms 检查一次这两个文件（比的是文件修改时间，不是内容轮询），
所以写入后约 0.1 秒内就会响应。

---

## 三、硬件要求

| 项 | 要求 |
|---|---|
| 屏幕 | 任意方形副屏，推荐 800×800 原生分辨率 |
| 显示模式 | **扩展模式**，不要用复制/镜像 |
| 缩放 | 100% 最好（程序内部按 800×800 硬编码坐标） |
| 系统 | Windows 7+（用 .NET Framework 4.0 编译） |
| 字体 | 微软雅黑（Windows 自带） |

程序通过 `Screen.AllScreens` 找"非主屏且宽高相等的屏"。
找不到就先隐藏自己，每 1.5 秒重试一次——所以拔线会消失、插回会自己回来。

> ⚠️ 如果屏幕是 1080p 等非方形分辨率，程序仍会全屏铺上去，
> 但脸会被拉伸。建议用 800×800。

---

## 四、表情状态（`face_cmd.txt`）

往文件里写**一个词**，程序就切到那个状态。

| 状态 | 眼睛 | 眉毛 | 整脸 | 用途 |
|---|---|---|---|---|
| `idle` | 全开 | 平 | 不动 | 待机（默认） |
| `calm` | 全开 | 压平 45% | 不动 | 平静 |
| `greet` | 全开 | 上扬 11px | 上提 5px | 打招呼 |
| `thinking` | 全开 | 左压 9px / 右挑 7px | 不动 | 思考（不自动回弹） |
| `placed` | 全开 | 上扬 9px | 上提 2px | 刚落子 |
| `win` | 全开 | 上扬 11px | 上提 3px | 赢 |
| `lose` | 全开 | 下压 15px | 下沉 5px | 输 |
| `draw` | 全开 | 微动 2px | 不动 | 平局 |

**自动回弹**：除 `thinking` 外，其余状态停留 2.6 秒后自动回到 `idle`。
`thinking` 会一直保持，直到你写别的状态进去。

**过渡**：所有变化都是插值动画（每帧向目标靠 18%），约 0.3 秒完成，不会瞬跳。

**眨眼**：每 1.5～4.5 秒一次，22% 概率连眨两下；
闭合到底（眼睛压成 5px 的缝），眉毛同步下沉 12px 并压扁 14%。

---

## 五、说话（`face_say.txt`）

### 模式 A：说一句

文件里写一句普通的话：

```
这一格我下中间，轮到你了。
```

- 打字机逐字出现，95ms 一个字
- 最长 36 字（超了自动截断）
- 说完停 1.2 秒，然后用 1.3 秒淡出
- 淡出后清空

### 模式 B：循环说一组

以 `@loop` 开头，句子之间用 `|` 分隔：

```
@loop 这一步走得稳。|别急，慢慢看棋盘。|你越来越会找位置了。|再来一局吧，我等你。
```

- 一句说完停 1.8 秒接下一句
- **最后一句话说完淡出**，停 1.5 秒，再从头开始
- 适合做"机器人在说话"的循环效果

### 模式 C：立即停止

```
@stop
```

清空字幕，停止一切说话。

### 打断

任何时候写入新内容，都会立即打断当前正在说的，换成新的。

---

## 六、渲染参数（改代码才能动）

| 参数 | 值 | 位置 |
|---|---|---|
| 脸的缩放 | 0.90（720×720 居中） | `FaceScale` 常量 |
| 背景色 | #040404 | `bg` 字段 |
| 字号 | 40px 微软雅黑 | `captionFont` |
| 语速 | 95ms/字 | `MsPerChar` 常量 |
| 字幕区 | x 20–780, y 676–794，居中后整体右移 28px | `DrawCaption` |
| 眨眼间隔 | 1500–4500ms | `AnimTick` |
| 连眨概率 | 22% | `AnimTick` |

改完用 `csc` 重新编译（见第八节）。

---

## 七、文件清单

| 文件 | 说明 |
|---|---|
| `FaceApp.exe` | 主程序（编译产物） |
| `FaceApp.cs` | 源码，全部逻辑在这一个文件里 |
| `face-800.png` | 上屏的脸，800×800（含黑底） |
| `face-800-black.png` | 同一张脸的备份 |
| `face-src.jpg` | 从 2048×2048 原图缩下来的中间版 |
| `face-original.jpg` | 原始素材（2048×2048） |
| `face_cmd.txt` | 状态指令文件（程序会读，也会被外部写） |
| `face_say.txt` | 说话指令文件 |
| `start-face.vbs` | 静默启动用（`wscript` 调起，无黑窗） |
| `preview.png` | 布局预览 |

---

## 八、编译

Windows 自带 .NET Framework 的编译器即可，不需要 Visual Studio：

```powershell
C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe `
  /nologo /target:winexe /out:FaceApp.exe `
  /r:System.Windows.Forms.dll /r:System.Drawing.dll FaceApp.cs
```

耗时约 1 秒。

---

## 九、和井字棋对接

这个程序**只管脸**，不下棋。棋局状态由外部程序驱动。

推荐流程（外部程序每隔 150～200ms 做一次）：

```python
import json, time, pathlib

FACE = pathlib.Path(r"D:\AureliaFace")

def set_state(s):
    (FACE / "face_cmd.txt").write_text(s, encoding="utf-8")

def say(text):
    (FACE / "face_say.txt").write_text(text, encoding="utf-8")

state = {}
while True:
    st = json.load(open("ttt_state.json", encoding="utf-8"))

    # 只在状态变化时才写文件，避免反复打断动画
    if st.get("outcome"):
        if st["outcome"] != state.get("outcome"):
            mapping = {"robot": "win", "human": "lose", "draw": "draw"}
            set_state(mapping[st["outcome"]])
            state["outcome"] = st["outcome"]

    elif st.get("phase") == "thinking" and state.get("phase") != "thinking":
        set_state("thinking")
        state["phase"] = "thinking"

    elif st.get("phase") == "placed" and state.get("phase") != "placed":
        set_state("placed")
        state["phase"] = "placed"

    else:
        state["phase"] = st.get("phase")

    time.sleep(0.15)
```

**注意**：

- 写文件前先判断"有没有变化"，否则每 200ms 写一次会让状态永远回不到 `idle`
- `thinking` 状态需要棋局那边提供 `phase` 字段（见下）
- 棋盘状态文件本身的字段说明见井字棋项目自带的 `README-TTT.md`

### 关于 `phase` 字段

原始井字棋代码只在**落子之后**写状态，机器人落子延迟只有 250～400ms，
外部轮询抓不到"正在思考"这个瞬间。

要做到"下棋过程中脸有反应"，需要在棋局那边补一个 `phase` 字段：

- `phase: "thinking"` —— 机器人开始算棋时写
- `phase: "placed"` —— 落子完成后写

改法见井字棋 `ttt_gui.py` 的 `robot_turn()`：落子前先写一次
`write_state(phase="thinking")`，用 `root.after(900, ...)` 延迟 900ms
再真正落子并写 `phase="placed"`。

---

## 十、已知限制

- **单机运行**，不接网络，状态文件必须在同一台机器上
- 屏幕必须是**扩展模式**；复制模式下程序会认成只有一块屏并隐藏
- 字幕**不会自动换行到第三行**，超过 36 字会被截断
- 表情只动**眼睛、眉毛、整脸位移**三项，嘴不动（原图嘴是细线，缩放效果差）
- 依赖微软雅黑；精简版 Windows 缺这个字体会退化成方块
- 程序不写注册表、不加开机自启，关了就是关了
