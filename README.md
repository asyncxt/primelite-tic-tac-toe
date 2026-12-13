# PrimeLite 井字棋 · 部署与检查手册

> 这份文档写给「接手的人或 AI」看的：按顺序照做就能跑起来，跑不起来时知道该看哪一行日志。
> 如果你只读一段，读 **第 6 节 检查程序** —— 这个项目的核心不是下棋，是**在真机出问题之前把问题抓出来**。

## 0. 接手 AI 的三条命令

不要先读代码。按顺序跑这三条，全绿再看别的：

```bash
cd code/v3-sim
python selftest.py                  # → 末尾必须是 15/15 通过
python main.py --sim --no-display   # → 末尾 "对局结束，结果 ..."，日志里无 ERROR
python main.py --dry-run --no-display --opponent optimal   # → 结果必须是 -1（平局）
```

任何一条不绿，直接跳到 **6.4 出事时看哪几个词** 对照日志关键字定位，不要靠猜。

---

## 1. 它是什么

Lite 双臂机器人（左右各一条臂 + 头部屏幕 + 头部相机）在真实棋盘上下井字棋：

```
相机拍图 → 视觉读出棋盘 → Minimax 决策 → 双臂取子/落子 → 再拍图自检 → 等对手 → 循环
```

代码只依赖一个「后端」接口：`call(tool, args, timeout) -> (dict, raw)`。
同一个业务代码，后端可以是：

| 后端 | `config.BACKEND` | 用途 |
|---|---|---|
| 真机 MCP server | `"mcp"` | 实际跑机器人（机器人端点 + PhysBrain 端点） |
| 虚拟硬件（几何仿真） | `"sim"` | 没真机时验收程序：几何 + 真出图 + 真定位 |
| 纯内存棋盘 | `--dry-run` | 连仿真都不跑，只验棋力与流程 |

**这台机器的电机坏了，所以默认的验收路径是第 3 节（仿真）+ 第 6 节（检查程序）。**

## 1.5 视觉链：真机和仿真走的是同一条路

视觉不是「直接拿到坐标」，而是按《PhysBrain 1.5 选手使用说明》的接口走：

```
get_camera_image → 图 → (按格裁剪) → pb_locate(target, image_base64)
                → point_pixels → vision.cell_of_point → 格子 → is_legal
```

仿真是**真的跑这一条**：`sim/camera.py` 把场景画成 JPEG，`sim/physbrain.py` 在图里找色块
（并就按文档的字段回答）。所以下面这些真机上的坑，在电脑上就会先撞一遍：

| 文档里的事实 | 后果 | 我们怎么对应 |
|---|---|---|
| `targets_per_call = 1`，返回**一个点** | 一色多子必然漏 | 默认 `VISION_MODE="roi"`：按格裁开逐格问（每次 18 次调用） |
| 坐标相对**你传的那张图** | 裁剪后是「小图坐标」 | ROI 模式只判「有没有点」，不用绝对坐标 |
| 失败不抛异常，返回 `ok:false` + `reason` | 静默变成「棋盘是空的」 | `vision.locate_raw` 原样带出 reason；可识别 not found / busy |
| `busy` + `retry_after_s`（每组 1 并发） | 并发时请求被拒 | 按 `retry_after_s` 自动重试，最多 `PB_RETRY_MAX` 次 |
| 单图 12MB、建议长边 ≤1280 | 大图更慢还可能被拒 | `capture_image` 存盘前就把长边缩到 `PB_MAX_IMAGE_SIDE` |
| `image_path` 只认服务端 /tmp | 远程用路径必失败 | 只用 `image_base64`；仿真对 `image_path` 直接返回拒绝 |
| 标注图 = 模型到底看了哪 | 唯一的验收证据 | 设 `PB_ANNOTATED_DIR` 就落盘存下来 |
| `derived_from` 可能是 `bbox` | 精度降级 | 出现时打日志提醒 |

**手臂挡住相机**这件事在仿真里是「画上去的」：夹爪画得比棋子宽（`SIM_GRIPPER_VISUAL_RADIUS`），
所以它悬在棋子正上方时色块被吃掉，`pb_locate` 会说 not present —— 视觉就这么漏了。
这不是 bug，是提醒你：**必须有落子后自检**（6.2）来兜，光靠视觉读数不够。

---

## 2. 目录

```
README.md                 ← 你正在读的
code/
  v1-original/            第一版参考实现（有致命 bug，仅归档，别拿去跑）
  v2-fixed/               修好 bug 的版本（无仿真）
  v3-sim/                 ★ 当前主线：v2 + 虚拟硬件
    main.py               入口：主循环、线程编排、参数解析
    selftest.py           ★ 虚拟硬件自检：10 条 PASS/FAIL
    motion.py             双臂动作（取子/放子/回安全位）
    vision.py             视觉读数（真机走相机+PhysBrain，仿真走几何）
    game_logic.py         棋盘、胜负、合法性校验、Minimax
    display.py            头部屏幕（tkinter，主线程）
    backend.py            后端选择（mcp / sim）
    mcpclient.py          MCP 会话复用与错误分类
    errors.py             错误类型（不依赖 mcp 包）
    config.py             ★ 所有可调数值都在这
    sim/world.py          几何：向量、距离、两连杆 IK、相机投影
    sim/robot.py          虚拟机器人：工具集 + 物理检查
    script_dsl.py         伪代码 → 机器人动作（解析 + 校验 + 干跑）
    demo.script           伪代码示例，11 个动作
    tools/run_script.py   跑伪代码脚本，--dry-run 不碰硬件，--out 出轨迹图
face/                      ★ 机器人脸部屏：Windows C# 独立 exe，文本文件驱动表情与字幕
logs/                     开发日志，一天一篇
reports/                  报告（含 改动说明.md：v1→v2 的逐条改动）
assets/                   图片、手册等素材
```

---

## 3. 干净机器上跑通仿真（5 分钟）

```bash
cd code/v3-sim
python selftest.py
```

仿真只需要 **Pillow**（虚拟相机要画图、裁格要读图）。`mcp` / `httpx` 只有真机那条链才要：
如果你的环境连 `python` 都没有图形库，加 `--no-display` 就行，别去装 tkinter。

期望输出末尾：`15/15 通过`。

再跑一整局：

```bash
python main.py --sim --no-display
```

期望日志末尾：`对局结束，结果 ...` 且没有 `ERROR`。

> 注意：`--sim` 和 `--dry-run` 都不需要 `mcp` 包。如果 `import mcp` 失败而你在跑这两个模式，
> 说明有人把 `import mcpclient` 放回了模块顶层 —— 它必须是延迟导入（见 `backend.py`、`vision.py`）。

---

## 4. 上真机

```bash
cd code/v3-sim
python -m pip install "mcp>=1.8" httpx Pillow
# Linux 还要：sudo apt install python3-tk
```

1. **配端点与令牌**（仓库里没有真值，必须自己给）：

   ```bash
   export ROBOT_MCP_URL=http://127.0.0.1:8765/mcp
   export ROBOT_MCP_TOKEN=<机器人本体的令牌>
   export PHYSBRAIN_MCP_URL=<视觉定位服务地址>
   export PHYSBRAIN_MCP_TOKEN=<视觉定位服务令牌>
   ```

   Windows 用 `set`，或者把 `.env.example` 抄成 `.env` 自己 source。仿真模式一个都不用设。
   然后改 `config.py` 的标定值（第 5 节），`BACKEND` 保持 `"mcp"`。
2. 确认能连上：
   ```bash
   python -c "import asyncio,backend; print(asyncio.run(backend.get_backend().call('arm',{'confirm':False})))"
   ```
   这条只验证「连得上、工具在」，不动机器人。
3. 先无界面跑一局做冒烟测试：
   ```bash
   python main.py --no-display
   ```
4. 正常跑（第二块屏当头部屏）：
   ```bash
   python main.py
   ```
   没有第二块屏：`python main.py --windowed`；屏序不对：`--screen 1`。

**上电前必看**：`config.HOME_LEFT / HOME_RIGHT` 是安全位，`ABOVE_BOARD_Z` 是平移高度。
这两个值错了，手臂第一次「回家」就会扫到棋盘。

---

## 5. 必须改的配置（`config.py`）

标定只需要动这几处，其余保持默认就能跑：

| 键 | 含义 | 默认 | 谁定 |
|---|---|---|---|
| `BOARD_ORIGIN` | (row0,col0) 格心的世界坐标 | (0.40,-0.10,0.05) | 现场标定 |
| `BOARD_DX` / `BOARD_DY` | 行距（x）/ 列距（y） | 0.05 / 0.10 | 现场标定 |
| `PIECE_PICKUP` | 取子区接近点 | (0.30,0,0.08) | 现场标定 |
| `CELL_PIXEL_ROIS` | 9 格在画面里的像素矩形 | 空（按九等分） | 填了就不用猜 |
| `PIXEL_ROW0_AT_BOTTOM` | row=0 在画面下半还是上半 | True | 现场确认，反了整盘颠倒 |
| `PLACE_Z_OFFSET` | 松爪点比格心高多少 | 0.022 | 现场确认 |
| `ARM_FOR_COL` | 哪一列用哪只手 | 0→left, 1/2→right | 现场确认 |
| `GRIPPER_SEND_WIDTH` | 夹爪工具是否吃 width 参数 | False | 查真机接口 |
| `SIM_LINK1/2`、`SIM_SHOULDER_*` | 仿真用的臂长与肩点 | 0.34/0.32 | 按真机倒推，改准了「够不着」才准 |

方向约定（**搞反了整局会「看着能跑、其实全错」**）：

```
row = 0 最靠近机器人，row 越大越远
col = 0 机器人视角最左，col 越大越往右
```

---

## 6. 检查程序（重点）

这个项目按「没有调试机会」设计：**每一处可能错的地方，都要有一句能自证的话，而不是靠人盯屏幕。**

分三层：① 静态自检（`selftest.py`）② 运行时自检（主循环里）③ 物理约束（仿真里）。

### 6.1 第一层：`python selftest.py`（10 条，离线可跑）

| # | 检查 | 抓的是什么错 | 判定方式 |
|---|---|---|---|
| 1 | 九格逐个放子 | 左右臂是否能真的把子放到每一格（几何上） | 9 次 `play_turn` 全成功 |
| 2 | 夹爪压进棋盘 | 末端高度算错（v1 就是这里扎进棋盘 4cm） | 期望抛「压进棋盘」 |
| 3 | 手臂降到桌面 | z 太小，会撞台面 | 期望抛「撞到桌面」 |
| 4 | 伸到够不着的地方 | 目标超出臂展 | 期望抛「够不着」 |
| 5 | 往已有棋子的格子放 | 叠子 / 空爪 | `play_turn` 必须返回 False |
| 6 | 在很高的地方松爪 | 棋子会弹走 | 期望抛「弹走」 |
| 7 | 手臂挡住相机 | 视觉被自身遮挡时不能硬着头皮下 | 读数必须 `ok=False` 且原因含「挡住」 |
| 8 | 手臂回安全位 | 回位后读数恢复正常 | 读数 `ok=True` |
| 9 | 像素映射上下颠倒 | 棋盘行号反转（最阴的一类错） | 翻转后读数必须对不上 |
| 10 | 一整局走完 | 全链路：取子→落子→换手→判定 | 红 vs 最优蓝 = 平局（-1） |
| 11 | `pb_capabilities` | 端点能力与文档不符（多目标/多并发） | `targets_per_call==1`、`max_concurrent==1`、`not_offered` 含 multi_object |
| 12 | 用 `image_path` 调定位 | 远程写不进服务端 /tmp | 必须返回 `ok:false` 且提示用 `image_base64` |
| 13 | 找一个不在画面里的目标 | 缺席判断被当成异常 | `ok:false` + reason 含 `not present`，不抛异常 |
| 14 | 服务忙 | 并发被拒后请求丢了 | 自动重试后能拿到点 |
| 15 | 一色三子 | single 模式漏子 | single 只看到 1 枚、roi 看到 3 枚 |

第 7 条注意：手臂挡在棋子上方时，视觉**可能什么都不报**（那个格子看起来就是空的）。
所以第 7 条验的不是「视觉能透过手臂看」，而是「读数和地面真值不一致，必须由落子自检兜住」。

**加一条检查的方法**（照葫芦画瓢）：

```python
# 想验「手臂抬得太低会撞桌面」：
ok, msg = await expect_error(
    sim().call("move_pose_linear",
               {"arm": "right", "pose": {"x": 0.30, "y": 0.02, "z": 0.002}}),
    "撞到桌面")
mark("手臂降到桌面 → 报错", ok, msg)
```

`expect_error(coro, 关键字)` 只在抛出 `BackendError` 且消息含关键字时算 PASS；
给 `mark(name, ok, msg)` 传 `ok=False` 就会在末尾统计里算失败。
**注意**：`motion.play_turn()` 会把 `MotionError` 吞掉并返回 `False`，
要验「动作层拒绝」就用 `is False` 判，要验「错误原因」就直接调 `sim().call(...)`。

### 6.2 第二层：主循环里的运行时自检

| 位置 | 做什么 | 参数 |
|---|---|---|
| `vision.read_board()` | 每次读数都跑 `game_logic.is_legal()`：棋子数差值、双赢、颜色冲突、格子重叠。不自洽就 `ok=False` | — |
| `main.read_verified()` | 读数不可信就重试，连续失败 → `Abort` 停下 | `MAX_VISION_RETRY=3` |
| `main.wait_opponent()` | 对手回合：连续 N 次读数一致 **且** 蓝子数量对上，才算对手走完（v1 是画面一动就抢跑） | `WAIT_BOARD_STABLE_READS=3`、`WAIT_POLL_SEC` |
| 落子后自检 | 放完一枚就重读棋盘，和预期比对，不符立刻 `Abort` | `VERIFY_AFTER_MOVE`（`--no-verify` 关闭） |
| `Abort` 收尾 | 任何异常 → `stop()` → `go_home()` → 退出，手臂不会停在半空 | — |
| 日志 | 全程写 `ttt.log`（决策、读数、每次动作、异常原因） | `--log FILE` |

**为什么落子自检重要**：它能区分「棋子没到位（机械问题）」和「视觉映射反了（软件问题）」——
两者都会导致棋盘和预期不符，但只有后者会在下一次读数里表现为整盘位移。

### 6.3 第三层：虚拟硬件的物理约束（`sim/robot.py`）

每个动作在**插值路径的每个中间点**都查，不是只看终点（`SIM_STEP=5mm`）。

| 约束 | 判据 | 参数 |
|---|---|---|
| 够不着 | 末端到肩点距离 > L1+L2 | `SIM_LINK1/2`、`SIM_SHOULDER_*` |
| 撞桌面 | 路径点 z < 5mm | 硬编码 0.005 |
| 压进棋盘 | 末端/臂段到棋盘长方体的距离 < 该段半径 | `SIM_GRIPPER_RADIUS`、`SIM_ARM_RADIUS`（小臂越靠手腕越细） |
| 两臂相撞 | 两臂线段最小距离 < 间隙 | `SIM_ARM_ARM_CLEARANCE=0.06` |
| 扫到棋子 | 靠肘侧的路径点与棋子中心距离 < 臂半径+棋子半径 | `PIECE_RADIUS` |
| 手里的子撞别的子 | 水平距 < 2R 且高差 < 棋子高度 | — |
| 空爪/叠子 | 松爪时目标格已有棋子；或根本没夹到 | — |
| 松爪太高 | 松爪点比落点高 > 0.03 | `SIM_MAX_RELEASE_HEIGHT` |
| 相机遮挡 | 手臂/夹爪画在棋子上面，色块被吃掉 → pb_locate 报 not present | `SIM_GRIPPER_VISUAL_RADIUS`、`SIM_PB_MIN_BLOB_AREA` |

挡住的棋子不会被返回，`vision` 因此拿到 `ok=False`，主循环按 6.2 的流程重试或停下。

### 6.4 出事时看哪几个词

在 `ttt.log` 里搜这些（都是中文关键词，直接 grep）：

```
够不着        臂展不够 → 改目标点或 SIM_LINK
撞到桌面      z 太小
压进棋盘      末端/臂段太低 → 查 PLACE_Z_OFFSET、ABOVE_BOARD_Z
两臂相撞      ARM_FOR_COL 选错手，或另一只臂没回安全位
扫到棋子      平移高度太低 → ABOVE_BOARD_Z
叠子          那一格其实有子 → 视觉漏判，或 AI 决策用了旧棋盘
弹走          松爪太高 → PLACE_Z_OFFSET
棋局不自洽    视觉读数错（映射反了 / 漏子 / 重合）
落子自检不符  棋子没到位，或坐标标定偏
not present   pb_locate 说图里没有这个目标 → 被挡住 / 真的没有 / target 太泛
busy          pb_locate 并发被拒（每组 1 并发）→ 已在重试，别自己加并发
image_base64  用了 image_path 调远程服务 → 改成传 base64
标注图        PB_ANNOTATED_DIR 里存的那张：看红点是不是点在棋子上
```

---

## 7. 版本历史

| 版本 | 状态 | 关键变化 |
|---|---|---|
| v1 | 归档 | 参考实现。视觉按「每格查一次定位」用法不成立、错误被吞成 False、安全高度算错、等对手抢跑、屏幕未接入 |
| v2 | 可用（未上真机） | 修上列 5 项；加干跑、落子自检、日志、屏幕接入 |
| v3 | 主线 | v2 + `sim/` 虚拟硬件 + `selftest.py` 10 条自检 |

细节见 `reports/改动说明.md`。

---

## 8. 想扩展的话

- **写新动作**：用伪代码，见 8.1；只有真要加原语时才动 `motion.py`。
- **跑一整局 / 换真机**：见 8.2，接口替换清单在 `docs/接口替换说明.md`。

### 8.2 一局完整流程（`flow.py`）+ 点位表

```bash
python flow.py --stub --demo-human          # 屏幕当棋盘，对手由程序代下，整局跑得完
python flow.py --stub --board "121......"   # 指定开局，机器人在屏幕上点
python flow.py                              # 接真机（McpBackend 还是空壳，会明确报错）
```

流程：**开始 → 读棋盘状态 → 算下一手（minimax）→ 落子 → 等人下完 → 循环 → 结束 → 回初始位**，
每一步配一句按局面挑的台词（能赢 / 必须挡 / 平常一手 / 等人 / 看到了）。

针对「一动位置就不行」，核心改动是**只记点位、不记轨迹**：

- `points.json` 存 `rest`（初始位）、`supply`（取子点）、`observe`（观察位）、
  `board.行,列` 九格格心，单位 mm，原点在基座。
- 动作形状由程序算（`pick_cap` / `place_cap` 都是显式的关节/末端指令），位置由点位给。
  棋盘挪了、桌子换了，重打点位即可，动作一行不用改。
- 打点工具：

```bash
python tools/record_points.py --list                    # 看现有点位
python tools/record_points.py --set board.1,1 500 0 240 # 直接写坐标
python tools/record_points.py --from-corners            # 量三个角，其余六格推出来
python tools/record_points.py --shift 0 0 -10           # 整体平移，桌子垫高了就用它
```

现在 `points.json` 里全是**设计值**，真机必须重打一遍。

`robot_api.py` 分两层：低层原语（`Backend`，9 个 async 方法，**这是要换成真机的那层**）
和高层动作（`Robot`，不用换）。替身 `StubBackend` 把头部屏幕当棋盘，
用红圈/绿圈表示落子，关节是内存里的数字；`StubBackend.wiggle()` 可以把 8 个关节逐个动一遍。

### 8.1 用伪代码指定机器人动作

`script_dsl.py` 把纯文本脚本逐行翻成 `motion.py` 的调用。写动作不用改 Python：

```
# demo.script
home                 # 两臂回安全位
open right           # 右手张爪
pick right           # 去取子区抓一个子
place right 1 1      # 落到正中间
close right
wait 0.2
goto 2 2             # 完整一回合（取子 → 落子 → 回位）
```

动词表：

| 动词 | 参数 | 作用 |
|---|---|---|
| `home` | — | 两臂回安全位 |
| `open` / `close` | `[left\|right]` | 张开 / 闭合夹爪，默认 right |
| `pick` | `[left\|right]` | 去取子区抓一个子 |
| `place` | `<arm> <row> <col>` | 把子放到 (row,col)，行列都是 0..2 |
| `move` | `<arm> <x> <y> <z>` | 直接到点（走三段式安全路径，单位米） |
| `wait` | `<秒>` | 停顿 |
| `goto` | `<row> <col>` | 完整一回合 |

跑法：

```bash
python tools/run_script.py demo.script --dry-run                 # 只算不动，打每行结果和途经点
python tools/run_script.py demo.script --dry-run --out trace.png # 顺带画俯视+侧视轨迹图
python tools/run_script.py demo.script                           # 真跑（按 config.BACKEND）
```

`--dry-run` 把后端换成一个只记账的桩，同一套 `motion` 代码照跑，抬升/平移/下降全按原样算，
一个字节都不发给机器。所以**语法错误、参数越界、路径撞障碍都能在连机器之前发现**，
报错带行号：

```
第 2 行：col 越界，只能是 0..2，看到 5
第 1 行：不认识的动词 'fly'
第 1 行：move 需要 4 个参数，给了 3 个
```


- **加一种物理错误**：在 `sim/robot.py::_check_point` 或 `_tool_gripper_*` 里加判定并 `raise errors.BackendError("原因")`，
  再在 `selftest.py` 里加一条 `expect_error`。
- **换真机接口**：只改 `mcpclient.py`（协议层）或 `backend.py`（换后端），业务代码不动。
- **换视觉**：只改 `vision.py::read_board`，返回值保持 `game_logic.ReadResult(board, ok, reason)`。
- **换屏幕**：`display.py` 只要求 `post_board/post_message/post_turn/post_result/post_close` + `mainloop`，
  换成网页/串口屏都行（换掉后主线程跑它的循环，工作线程只 post）。

## 9. 安全边界

- `stop()` 和 `go_home()` 在所有异常路径都会执行一次；但**它们本身也可能失败**，此时日志会写
  「回安全位失败，手臂可能没回去」——看到这句必须人工确认手臂位置再继续。
- 仿真通过 ≠ 真机安全。仿真用的是近似连杆与近似碰撞半径，不能替代现场低速试跑。
- **令牌**：`code/v3-sim/config.py` 从环境变量读 `ROBOT_MCP_*` / `PHYSBRAIN_MCP_*`，
  仓库里不留真值（见 `.env.example`）。`code/v1-original/` 与 `code/v2-fixed/` 里的
  令牌与内网地址已清空，那两份是归档，跑之前自己填。
  本仓库是公开的，**任何凭证都不要提交**；历史上如果有过凭证，请视为已泄露并轮换。
