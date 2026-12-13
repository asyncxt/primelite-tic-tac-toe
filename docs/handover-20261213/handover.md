# 黑星 · PrimeLite 井字棋 —— 交接包

导出于 2026-12-13。这个包是「机器人比赛」群这几天全部工作的汇总，拿到它就能接着往下做。

## 一、这是什么

用一台 PrimeLite 机械臂和人对下井字棋：机械臂自己看棋盘、自己算、自己落子，同时在一块 800×800 的小屏上显示「左边棋盘 + 右边真实函数调用日志」。

- 仓库（本机）：`仓库根目录`
- 远端：`https://github.com/asyncxt/primelite-tic-tac-toe`（main 分支，MIT）
- 当前提交：`5e2439f`「动作改成下发后等停：加 wait_motion_done，每段 await 到位再走下一段」
- 代码目录：`code/v3-sim/`（v1-original / v2-fixed 是历史版本，保留作对照）

## 二、现在到哪一步了

**已经能跑完整一局，但是在仿真替身（stub）上跑，真机还没接。**

跑法（本机 Python 带 Pillow，不要用系统那个商店占位符的 python）：

```
cd code/v3-sim
python selftest.py        # 自检 15/15
python flow.py --stub --window --display dev --screen 2 --pace 15
```

`--stub` 用替身后端（不碰硬件），`--window` 把小屏窗口投到第 3 块屏（机器人头屏 800×800），`--pace` 是每手间隔秒数。人在旁边落子时，程序靠读棋盘发现变化。

## 三、真机上还缺什么（这是接手第一件要干的事）

按依赖顺序：

1. **`robot_api.McpBackend` 全是空壳**，每个方法抛 `NotImplementedError`，里面写了「这里该填什么」。要填的是：`connect / get_joint / set_joint / move_cart / set_gripper / read_board / show_board / say / wait_motion_done`。
2. **`wait_motion_done` 是最容易漏的一个**。`set_joint`、`move_cart` 返回只代表「命令已受理」，不代表动到位。上层已经改成「下发 → 等停 → 再走下一段」，只要把这个方法换成真判据，上层一行都不用改。文档里写了三种实现路线和四个坑（固定 sleep 不行、冻结帧会假不变、超时必须抛错、CAN BUS-OFF 时读数也不动）。
3. **点位表必须重打**。`points.json` 现在全是设计值（棋盘 400/500/600 × -100/0/100 × z240 等），到了真机上格心在哪不知道。用 `tools/record_points.py` 重新记录：`--set` 记单个点、`--from-corners` 用四个角点反推九格、`--shift` 整体平移、`--record` 带机械臂实测。
4. **横向接近（`APPROACH_MODE="lateral"`）目前是关掉的**。原因：50mm 格心间距下横着进会蹭到相邻格的子。要开它，先实测格心间距，够宽再开。

## 四、包里有什么

| 文件/目录 | 内容 |
| --- | --- |
| `00-先看这个.md` | 就是这份说明 |
| `01-对话记录.md` | 「机器人比赛」群 117 条完整对话（12-11 17:15 ~ 12-13 12:12），按时间排，`Aurelia(机器人)` 是 AI 助手发言 |
| `02-代码/` | 完整仓库副本（不含 .git） |
| `03-对话记录-原始.jsonl` | 原始聊天流水，程序可读（每行一条 JSON：`t` 毫秒时间戳、`who`、`uid`、`text`） |

代码目录里值得先看的：

| 路径 | 说明 |
| --- | --- |
| `code/v3-sim/robot_api.py` | **后端抽象层**。`Backend` 定义原语，`StubBackend` 是仿真替身，`McpBackend` 是要填的真机壳，`Robot` 是高层动作 |
| `code/v3-sim/flow.py` | 整局流程：开局 → 读棋盘 → minimax 决策 → 落子 → 等人 → 循环 → 回初始位 |
| `code/v3-sim/screen_board.py` | 那块小屏的界面（棋盘 + 函数调用日志 + 台词） |
| `code/v3-sim/points.py` `points.json` | 点位表方案：只记点位、不记关节轨迹，换场地重打点就行 |
| `code/v3-sim/selftest.py` | 自检 15 条，改完代码先跑它 |
| `docs/接口替换说明.md` | **接手必读**，逐条列了每个原语的语义、参数和真机怎么填 |
| `docs/开发时间线-黑星-v1.pdf` | 这几天怎么一步步走到现在的 |
| `docs/media/robot-demo-2026-12-13.mp4` | 真机演示视频（横向取放） |
| `reports/标定清单.md` | 上真机前要量的东西清单 |
| `reports/改动说明.md` | 每轮改了什么、为什么 |
| `logs/` | 过程记录 |

## 五、几个硬信息，别踩

- 桌面离基座 **170 mm**（`config.TABLE_Z = 0.170`，实测值），棋盘高度、取子高度都跟着它算。
- 机器人头屏是 **800×800，坐标 x=2560** 那块（机器的第 3 块屏），投窗口要用那个屏，别抢主屏。
- 系统默认 `python` 是微软商店的占位符，跑不起来，要用上面那个 `bili-env` 的 python。
- 机械臂的动作速度是**公开的**：`StubBackend.CART_SPEED_MM_S = 250`、`JOINT_SPEED_DEG_S = 120`，这是仿真里用来估算等待时长的名义值，真机接上以后要按实测改。

## 六、下一步建议

先别急着写新功能，按这个顺序：**填 `wait_motion_done` 和 `move_cart` 两个方法 → 真机手动测一个点位 → 用 `record_points.py` 打完整张点位表 → 跑一局只有落子没有对局的空盘测试 → 再开整局**。
