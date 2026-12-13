"""机器人接口：一份「我们假设真机应该长什么样」的约定，外加一个能真跑的替身。

分两层，别混在一起
------------------
1. **低层原语（Backend）**：关节、夹爪、视觉、说话。这是要跟真的 MCP 对齐的那一层。
   真机那边有 18 个 MCP 工具，这里把用得到的那些抽象成下面这几个 async 方法。
2. **高层动作（Robot）**：取子、落子、回初始位。这些不该由真机提供，
   而是我们根据点位表 + 低层原语拼出来的，所以换真机时高层不用改。

关节级：每条臂 8 个电机
-----------------------
    shoulder_pitch / shoulder_roll / shoulder_yaw
    elbow_pitch / elbow_roll
    wrist_pitch / wrist_roll
    gripper                 ← 夹爪开合单算一个通道

名字是按真机 FAULT 日志里出现过的 left_shoulder_roll 推的。接上真机的第一件事，
就是把这份名字和 MCP 工具的关节名对齐；对不上就改 points.JOINTS，别在这里改逻辑。

现在有哪两个 Backend
---------------------
- StubBackend：**不用任何硬件就能跑完整局**。落子不动机器人，而是把头部屏幕当棋盘，
  用红圈/绿圈画出来；关节动作全部记日志，可以单独 wiggle 一遍看每个关节动没动。
- McpBackend：占位，还没接。所有方法直接抛 NotImplementedError 并说明要换成什么，
  免得有人以为它已经能用了。
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Dict, List, Optional

import game_logic
from points import ARMS, JOINTS, Point, Points

log = logging.getLogger(__name__)


class Backend:
    """低层原语的抽象。真机实现要满足这组签名。"""

    async def connect(self) -> None:
        raise NotImplementedError

    async def close(self) -> None:
        raise NotImplementedError

    async def get_joint(self, arm: str, joint: str) -> float:
        """读一个关节角，单位度。"""
        raise NotImplementedError

    async def set_joint(self, arm: str, joint: str, deg: float, speed: float = 0.3) -> None:
        """把一个关节转到 deg 度。speed 是 0..1 的比例。"""
        raise NotImplementedError

    async def move_cart(self, arm: str, x_mm: float, y_mm: float, z_mm: float,
                        speed: float = 0.3) -> None:
        """末端到 (x,y,z)，毫米，基座原点。真机上等价于 MCP 的位姿运动工具。"""
        raise NotImplementedError

    async def set_gripper(self, arm: str, opening: float) -> None:
        """0 = 夹紧，1 = 全开。"""
        raise NotImplementedError

    async def read_board(self) -> List[List[int]]:
        """读棋盘：3x3，0 空 / 1 机器人 / 2 人。视觉没把握就抛错，别猜。"""
        raise NotImplementedError

    async def show_board(self, board: List[List[int]], message: str = "") -> None:
        """在头部屏幕上显示棋盘。"""
        raise NotImplementedError

    async def say(self, text: str) -> None:
        """说一句话。真机接 TTS，替身打印。"""
        raise NotImplementedError

    async def wait_motion_done(self, arm: str, timeout: float = 30.0) -> None:
        """**等到这条臂真的停下来**。命令返回 ≠ 动作做完。

        上一个 set_joint / move_cart 只是「已受理」，机械臂还在路上。
        下一步一定要等这个返回，否则会在上一段没走完的时候下发下一段——
        轻则路径串了，重则两段叠加甩出去。
        """
        raise NotImplementedError


# ---------------------------------------------------------------------------
# 替身：不用硬件，屏幕当棋盘
# ---------------------------------------------------------------------------

class StubBackend(Backend):
    """把「机器人」换成一块屏幕：落子表现为棋盘上多一个红圈/绿圈。

    关节是有的，但只是内存里的数字，set_joint 会真的改它，get_joint 读回来一致——
    所以上层逻辑（限位、回位、动作序列）能照样验，只有物理世界是假的。
    """

    # 关节限位（度）。真机的真实限位从 MCP 读，这里给一组宽松的保守值，
    # 越界就报错而不是悄悄转过去。
    LIMITS = {
        "shoulder_pitch": (-120.0, 120.0),
        "shoulder_roll": (-90.0, 90.0),
        "shoulder_yaw": (-150.0, 150.0),
        "elbow_pitch": (0.0, 145.0),
        "elbow_roll": (-90.0, 90.0),
        "wrist_pitch": (-95.0, 95.0),
        "wrist_roll": (-180.0, 180.0),
        "gripper": (0.0, 100.0),          # 当成 0..100 的开合百分比，和真机同口径
    }

    def __init__(self, display=None, quiet: bool = False, log_hook=None):
        self._joints: Dict[str, Dict[str, float]] = {
            arm: {j: 0.0 for j in JOINTS} for arm in ARMS
        }
        self._cart: Dict[str, tuple] = {arm: (0.0, 0.0, 0.0) for arm in ARMS}
        self._board = game_logic.empty_board()
        self._display = display
        self._quiet = quiet
        self._hook = log_hook          # 每条调用往屏幕上打一行
        self._busy: Dict[str, float] = {arm: 0.0 for arm in ARMS}   # 这条臂忙到什么时候
        self._t0 = time.time()
        self.started = False
        self.move_count = 0
        self.joint_calls = 0

    def _trace(self, line: str) -> None:
        """真实函数调用日志：一进方法就打，不是事后总结。"""
        text = f"{time.time() - self._t0:6.1f}s  {line}"
        if not self._quiet:
            print(f"    {text}")
        if self._hook is not None:
            try:
                self._hook(text)
            except Exception:
                pass

    async def connect(self) -> None:
        self._trace("connect()")
        self.started = True
        log.info("替身后端就绪：关节 %d 个，屏幕 %s",
                 len(ARMS) * len(JOINTS), "已接" if self._display else "无")

    async def close(self) -> None:
        self._trace("close()")
        self.started = False

    async def get_joint(self, arm: str, joint: str) -> float:
        self._check(arm, joint)
        return self._joints[arm][joint]

    async def set_joint(self, arm: str, joint: str, deg: float, speed: float = 0.3) -> None:
        self._check(arm, joint)
        lo, hi = self.LIMITS[joint]
        if not lo <= deg <= hi:
            raise ValueError(f"{arm} 的 {joint} 目标 {deg:.1f}° 超出限位 [{lo}, {hi}]")
        self._trace(f"set_joint {arm}.{joint} {deg:.1f} v{speed:g}")
        delta = abs(float(deg) - self._joints[arm][joint])
        self._mark_busy(arm, delta / (self.JOINT_SPEED_DEG_S * max(0.05, speed)) + self.SETTLE_SEC)
        self._joints[arm][joint] = float(deg)
        self.joint_calls += 1

    async def move_cart(self, arm: str, x_mm: float, y_mm: float, z_mm: float,
                        speed: float = 0.3) -> None:
        self._trace(f"move_cart {arm} ({x_mm:.0f},{y_mm:.0f},{z_mm:.0f}) v{speed:g}")
        cx, cy, cz = self._cart.get(arm, (0.0, 0.0, 0.0))
        dist = ((x_mm - cx) ** 2 + (y_mm - cy) ** 2 + (z_mm - cz) ** 2) ** 0.5
        self._mark_busy(arm, dist / (self.CART_SPEED_MM_S * max(0.05, speed)) + self.SETTLE_SEC)
        self.move_count += 1
        self._cart[arm] = (x_mm, y_mm, z_mm)

    def get_cart(self, arm: str):
        return self._cart.get(arm)

    async def set_gripper(self, arm: str, opening: float) -> None:
        opening = max(0.0, min(1.0, float(opening)))
        self._trace(f"gripper {arm} {opening:.2f}")
        self._mark_busy(arm, self.GRIPPER_SEC)
        self._joints[arm]["gripper"] = opening * 100.0

    async def read_board(self) -> List[List[int]]:
        self._trace("read_board()")
        return game_logic.clone(self._board)

    async def show_board(self, board: List[List[int]], message: str = "") -> None:
        self._trace("show_board 3x3" + (f" msg={message[:14]}" if message else ""))
        self._board = game_logic.clone(board)
        if self._display is not None:
            try:
                self._display.post_board(board)
                if message:
                    self._display.post_message(message)
            except Exception as exc:                          # 屏幕坏了不能拖垮对局
                log.warning("屏幕没画上去：%s", exc)
        if not self._quiet:
            log.info("屏幕棋盘：\n%s%s", game_logic.format_board(board),
                     f"\n  {message}" if message else "")

    async def say(self, text: str) -> None:
        self._trace(f"say {text[:16]}")
        if self._display is not None:
            try:
                self._display.post_message(text)
            except Exception:
                pass

    # ---- 运动时长：让 await 有真实意义 ----

    # v=1.0 时的名义速度。真机接上以后按实测改这两个数，别信这里的。
    CART_SPEED_MM_S = 250.0
    JOINT_SPEED_DEG_S = 120.0
    GRIPPER_SEC = 0.3
    SETTLE_SEC = 0.2

    def _mark_busy(self, arm: str, duration: float) -> None:
        until = time.time() + max(0.0, duration)
        self._busy[arm] = max(self._busy.get(arm, 0.0), until)

    async def wait_motion_done(self, arm: str, timeout: float = 30.0) -> None:
        """等这条臂停下来。命令只是受理，这一段才是「真的到位」。"""
        remain = self._busy.get(arm, 0.0) - time.time()
        if remain <= 0:
            return
        if remain > timeout:
            raise TimeoutError(f"{arm} 臂 {timeout:.0f}s 还没停，卡住了")
        self._trace(f"wait_motion_done {arm} {remain:.2f}s")
        await asyncio.sleep(remain)
        self._busy[arm] = 0.0

    def _check(self, arm: str, joint: str) -> None:
        if arm not in ARMS:
            raise ValueError(f"臂只能是 {ARMS}，拿到 {arm!r}")
        if joint not in JOINTS:
            raise ValueError(f"关节只能是 {JOINTS}，拿到 {joint!r}")

    # ---- 只给替身用的调试手段 ----

    async def wiggle(self) -> None:
        """每个关节单独动一下，验证「分解到关节」这条路是通的。"""
        for arm in ARMS:
            for joint in JOINTS:
                lo, hi = self.LIMITS[joint]
                mid = (lo + hi) / 2.0
                await self.set_joint(arm, joint, mid - 3.0, speed=0.2)
                await self.set_joint(arm, joint, mid + 3.0, speed=0.2)
                await self.asyncio_sleep(0.0)

    @staticmethod
    async def asyncio_sleep(sec: float) -> None:
        if sec > 0:
            await asyncio.sleep(sec)


# ---------------------------------------------------------------------------
# 真机：还没接
# ---------------------------------------------------------------------------

class McpBackend(Backend):
    """真机后端。**现在是空的**，接的时候只改这个类，上面两层一行不用动。

    每一处要换的接口都写在 NotImplementedError 的说明里，也可以看
    docs/接口替换说明.md。
    """

    def __init__(self, url: str = "", token: str = ""):
        self.url, self.token = url, token

    async def connect(self) -> None:
        raise NotImplementedError(
            "接真机：把 mcpclient.get_client(url, token, 'robot') 拿到的会话存下来；"
            "连上之后先 enable /lite_move_controller，再 arm(confirm=True)。"
            "文档里记的故障：只 arm 不 enable，目标下发后关节不动。")

    async def close(self) -> None:
        raise NotImplementedError("接真机：关掉 MCP 会话，顺手 stop() 一次。")

    async def get_joint(self, arm: str, joint: str) -> float:
        raise NotImplementedError(
            "接真机：读关节角。注意别信时间戳新鲜的数据——电机掉线时控制器会用新时间戳"
            "重发冻结帧或补零。要做两次采样比对，全零或完全不变就当不可信。")

    async def set_joint(self, arm: str, joint: str, deg: float, speed: float = 0.3) -> None:
        raise NotImplementedError(
            "接真机：对应 MCP 的关节运动工具（左臂 id 11-18 / 右臂 id 21-28）。"
            "下发前先查限位；关节越界在真机上是**锁存**状态，clear_fault 清不掉，"
            "要先把物理姿态摆正再清。")

    async def move_cart(self, arm: str, x_mm: float, y_mm: float, z_mm: float,
                        speed: float = 0.3) -> None:
        raise NotImplementedError(
            "接真机：对应 MCP 的位姿运动工具。或者换成「按录制关节轨迹回放」——"
            "那正是现在真机在用的方案；如果是回放，就把 x/y/z 当成轨迹库的键，"
            "用点位最近邻挑一条回放。")

    async def set_gripper(self, arm: str, opening: float) -> None:
        raise NotImplementedError("接真机：MCP 的夹爪闭合工具，0=夹紧 1=全开。")

    async def read_board(self) -> List[List[int]]:
        raise NotImplementedError(
            "接真机：相机取图 → PhysBrain 定位 → 像素映射到格子。"
            "现在 vision.py 的 _point_in_cell 还是占位实现（恒返回 True），"
            "棋盘 ROI 没标定，替换时先用四个角点求平面单应，别上完整内外参。")

    async def show_board(self, board: List[List[int]], message: str = "") -> None:
        raise NotImplementedError("接真机：调 display.HeadDisplay（外接屏）即可，这条已经能用。")

    async def say(self, text: str) -> None:
        raise NotImplementedError("接真机：接 TTS；先 print 也能跑。")

    async def wait_motion_done(self, arm: str, timeout: float = 30.0) -> None:
        raise NotImplementedError(
            "接真机：**这是最容易漏的一个缺口**。set_joint / move_cart 只是「受理」，"
            "机械臂还在路上，必须在这里等到真的停稳再返回，否则下一段会在没走完时下发，"
            "两段指令叠在一起。三种写法，按你手上有什么选：\n"
            "  (a) 有状态话题：订阅 /lite_move_controller 的状态，"
            "目标位姿与实际位姿差小于容差、且连续两次采样不变 → 认为到位；\n"
            "  (b) 只有读数：循环 get_joint 全关节，|实际-目标| < 0.5° 且两次采样完全相同 → 到位；\n"
            "  (c) 只有阻塞式工具：如果 MCP 那个工具本身是收到即返回，就不能靠它，"
            "退回 (b)。\n"
            "注意别踩的坑：\n"
            "  · 别用固定 sleep 代替——慢动作会截断、快动作会白等；\n"
            "  · 电机掉线时 ros2_control 会用新时间戳重发冻结帧，"
            "「读数不变」也可能是假的，要同时查整臂是否全零、是否整段完全一致；\n"
            "  · 超过 timeout 必须抛错，不要无限等——卡死时人要知道是哪条臂卡住了；\n"
            "  · CAN 侧 BUS-OFF 时读数也不会变，先看 can state，别当成动作慢。")


# ---------------------------------------------------------------------------
# 高层动作：点位表 + 低层原语 → 一套能用的动作
# ---------------------------------------------------------------------------

class Robot:
    """把点位表和低层原语拼成「取子、落子、回位」这些真正的动作。

    换真机时这个类不用改：它只认 Backend 的接口和 Points 的数据。
    """

    # 速度档位（0..1）
    V_TRAVEL = 0.5
    V_APPROACH = 0.25
    V_GRIP = 0.2
    # 单段动作最多等多久；超了就是卡住，报错交给人
    MOVE_TIMEOUT = 30.0

    def __init__(self, backend: Backend, points: Points, arm: str = "left"):
        self.b = backend
        self.p = points
        self.arm = arm

    # ---- 生命周期 ----

    async def start(self) -> None:
        await self.b.connect()
        await self.go_rest()

    async def finish(self) -> None:
        """收工：松爪、回初始位、关后端。中途出错也要走到这里。"""
        try:
            await self.b.set_gripper(self.arm, 1.0)
            await self.go_rest()
        finally:
            await self.b.close()

    # ---- 位姿动作 ----

    async def _goto(self, point: Point, speed: float = V_TRAVEL) -> None:
        """到点位。有点位自带的关节角就逐个关节下发，否则走笛卡尔。

        下发完必须等这条臂停稳——命令只是受理，这一步才是真的到位。
        """
        if point.joints:
            for joint in JOINTS:
                key = f"{self.arm}.{joint}"
                if key in point.joints:
                    await self.b.set_joint(self.arm, joint, point.joints[key], speed)
                    await self.b.wait_motion_done(self.arm, self.MOVE_TIMEOUT)
        else:
            await self.b.move_cart(self.arm, point.x, point.y, point.z, speed)
            await self.b.wait_motion_done(self.arm, self.MOVE_TIMEOUT)

    async def go_rest(self) -> None:
        await self._goto(self.p.rest, self.V_TRAVEL)

    async def go_observe(self) -> None:
        await self._goto(self.p.observe, self.V_TRAVEL)

    # ---- 分解动作：每个关节单独说清楚 ----

    async def open_gripper(self) -> None:
        await self.b.set_gripper(self.arm, 1.0)
        await self.b.wait_motion_done(self.arm, self.MOVE_TIMEOUT)

    async def close_gripper(self) -> None:
        await self.b.set_gripper(self.arm, 0.0)
        await self.b.wait_motion_done(self.arm, self.MOVE_TIMEOUT)

    async def pick_cap(self) -> None:
        """取子：开到取子点上方 → 落下去 → 夹 → 抬起来。

        分解到关节的意思是：每一段都是显式的关节/末端指令，
        不是一整条录好的轨迹，所以任何一段都能单独拿出来调。
        """
        supply = self.p.supply
        await self.open_gripper()
        await self._goto(supply.moved(dz=+60), self.V_TRAVEL)     # 上方悬停
        await self._goto(supply, self.V_APPROACH)                  # 落下去
        await self.close_gripper()                                 # 夹
        await self._goto(supply.moved(dz=+60), self.V_APPROACH)    # 抬起来

    async def place_cap(self, row: int, col: int) -> None:
        """落子：到格心上方 → 落下去 → 松爪 → 抬走。格心来自点位表。"""
        cell = self.p.cell(row, col)
        await self._goto(cell.moved(dz=+60), self.V_TRAVEL)
        await self._goto(cell, self.V_APPROACH)
        await self.open_gripper()
        await self._goto(cell.moved(dz=+60), self.V_APPROACH)

    async def play_move(self, row: int, col: int, board: List[List[int]]) -> None:
        """一整个回合：取子 → 落子 → 回初始位 → 屏幕更新。"""
        await self.pick_cap()
        await self.place_cap(row, col)
        await self.go_rest()
        new_board = game_logic.apply_move(board, row, col, game_logic.RED)
        await self.b.show_board(new_board)

    # ---- 感知 ----

    async def read_board(self) -> List[List[int]]:
        await self.go_observe()
        return await self.b.read_board()
