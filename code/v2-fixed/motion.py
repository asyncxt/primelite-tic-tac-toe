"""机器人运动控制：通过 MCP 工具操作 Lite 双臂。

相对第一版：
1. 会话交给 mcpclient（复用 + 正确关闭），失败不再被吞掉，会带原因打日志；
2. _safe_move_to 真正是「原地上抬 → 安全高度平移 → 慢降」三段：
   靠本地记录的位姿决定要不要抬，不再出现两步目标点相同的空动作，
   也不会斜着窜过去刮到棋子；
3. 回安全位之前先抬到安全高度，避免在低空横扫棋盘；
4. 每次调用独立超时，卡死会报错而不是无限等；
5. 失败时尽力收尾（松爪 + 回位），不把棋子带走。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Tuple

import config
import mcpclient

log = logging.getLogger(__name__)

SAFE_Z = config.ABOVE_BOARD_Z + 0.05

LEFT = "left"
RIGHT = "right"


class MotionError(RuntimeError):
    """一次运动没做完。"""


# 本地维护的位姿估计：初始按安全位算，每次移动成功后更新。
# 用它来代替“查当前位姿”的接口，避免依赖真机上不一定存在的 get_pose。
_LAST = {LEFT: tuple(config.HOME_LEFT), RIGHT: tuple(config.HOME_RIGHT)}


def _client() -> mcpclient.McpClient:
    return mcpclient.get_client(config.ROBOT_MCP_URL, config.ROBOT_MCP_TOKEN, "robot")


def last_pose(arm: str) -> Tuple[float, float, float]:
    return _LAST[arm]


async def _call(name: str, args: dict, timeout: float = config.CALL_TIMEOUT_SEC) -> dict:
    try:
        data, _ = await _client().call(name, args, timeout)
        return data
    except mcpclient.McpError as exc:
        log.error("MCP 动作 %s 失败：%s", name, exc)
        raise MotionError(str(exc)) from exc


# ---------------------------------------------------------------------------
# 原子动作
# ---------------------------------------------------------------------------

async def arm() -> bool:
    try:
        await _call("arm", {"confirm": True})
    except MotionError:
        return False
    await asyncio.sleep(0.5)
    return True


async def stop() -> bool:
    try:
        await _call("stop", {})
        return True
    except MotionError:
        return False


async def _move(arm_name: str, x: float, y: float, z: float, speed: float) -> None:
    await _call("move_pose_linear", {
        "arm": arm_name,
        "pose": {"x": float(x), "y": float(y), "z": float(z)},
        "speed_scale": float(speed),
    })
    _LAST[arm_name] = (float(x), float(y), float(z))
    await asyncio.sleep(config.SETTLE_SEC)


async def gripper_open(arm_name: str = RIGHT) -> None:
    args = {"arm": arm_name}
    if config.GRIPPER_SEND_WIDTH:
        args["width"] = config.GRIPPER_OPEN_WIDTH
    await asyncio.sleep(config.GRIPPER_SETTLE_SEC)
    await _call("gripper_open", args)
    await asyncio.sleep(config.GRIPPER_SETTLE_SEC)


async def gripper_close(arm_name: str = RIGHT) -> None:
    args = {"arm": arm_name}
    if config.GRIPPER_SEND_WIDTH:
        args["width"] = config.GRIPPER_CLOSED_WIDTH
    await asyncio.sleep(config.GRIPPER_SETTLE_SEC)
    await _call("gripper_close", args)
    await asyncio.sleep(config.GRIPPER_SETTLE_SEC)


# ---------------------------------------------------------------------------
# 组合动作
# ---------------------------------------------------------------------------

async def safe_move_to(arm_name: str, x: float, y: float, z: float) -> None:
    """原地上抬到安全高度 → 在安全高度平移 → 慢降到目标。"""
    cx, cy, cz = _LAST[arm_name]

    # ① 只抬 z，不动 x/y
    if cz < SAFE_Z:
        await _move(arm_name, cx, cy, SAFE_Z, config.V_ASCEND)

    # ② ③ 平移 + 下降（目标本来就高，就直接过去）
    if z >= SAFE_Z:
        await _move(arm_name, x, y, z, config.V_TRANSLATE)
    else:
        await _move(arm_name, x, y, SAFE_Z, config.V_TRANSLATE)
        await _move(arm_name, x, y, z, config.V_DESCEND)
        await asyncio.sleep(0.5)   # 下降后停稳再夹/放


async def go_home() -> bool:
    ok = True
    for arm_name, home in ((RIGHT, config.HOME_RIGHT), (LEFT, config.HOME_LEFT)):
        try:
            cx, cy, cz = _LAST[arm_name]
            if cz < SAFE_Z:
                await _move(arm_name, cx, cy, SAFE_Z, config.V_ASCEND)
            await _move(arm_name, home[0], home[1], home[2], config.V_TRANSLATE)
        except MotionError:
            ok = False
            log.error("回收 %s 臂失败，手臂可能没回安全位", arm_name)
    return ok


async def pickup_piece() -> None:
    """取子：开爪 → 到取子点上方 → 慢降 → 夹 → 抬回安全高度。"""
    px, py, pz = config.PIECE_PICKUP
    grasp_z = pz + config.PICKUP_GRASP_DZ

    await gripper_open(RIGHT)
    await safe_move_to(RIGHT, px, py, grasp_z)
    await gripper_close(RIGHT)
    # 抬回取子区上方，别贴着棋盘横移
    cx, cy, _ = _LAST[RIGHT]
    await _move(RIGHT, cx, cy, max(pz + 0.06, SAFE_Z), config.V_ASCEND)
    await asyncio.sleep(0.3)


async def place_piece(row: int, col: int) -> None:
    """放子：到格子上方 → 慢降 → 松爪 → 抬回安全高度。"""
    cx, cy, cz = config.CELL_CENTERS[(row, col)]
    place_z = cz + config.PLACE_Z_OFFSET

    await safe_move_to(RIGHT, cx, cy, place_z)
    await gripper_open(RIGHT)
    await _move(RIGHT, cx, cy, SAFE_Z, config.V_ASCEND)
    await asyncio.sleep(0.3)


async def _recover() -> None:
    """出错时的收尾：先松爪，再回安全位。都不保证成功。"""
    try:
        await gripper_open(RIGHT)
    except MotionError:
        pass
    try:
        await go_home()
    except MotionError:
        pass


async def play_turn(row: int, col: int) -> bool:
    """完整一步：取子 → 放置 → 回位。返回是否全部成功。"""
    if not (0 <= row <= 2 and 0 <= col <= 2):
        log.error("落子坐标越界 (%s,%s)", row, col)
        return False

    log.info("取子")
    try:
        await pickup_piece()
    except MotionError as exc:
        log.error("取子失败：%s", exc)
        await _recover()
        return False

    log.info("放到 (%s,%s)", row, col)
    try:
        await place_piece(row, col)
    except MotionError as exc:
        log.error("放置失败：%s", exc)
        await _recover()
        return False

    log.info("回安全位")
    if not await go_home():
        log.error("回位不完整，请人工确认手臂状态")
        return False
    return True


async def close() -> None:
    await mcpclient.close_all()
