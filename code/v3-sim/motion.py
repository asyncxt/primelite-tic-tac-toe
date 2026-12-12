"""机器人运动控制：通过后端（真机 MCP / 虚拟硬件）操作双臂。

相对第一版：
1. 会话与错误交给 backend + mcpclient，失败会带原因打日志，不再静默成功；
2. _safe_move_to 真正是「原地上抬 → 安全高度平移 → 慢降」三段，
   位姿靠本地记账，不再是两步目标点相同的空动作；
3. 回安全位之前先抬到安全高度，避免低空横扫棋盘；
4. 每次调用独立超时，卡死会报错而不是无限等；
5. 按列选手：右手去够最左列得横跨身体，真机上容易和另一只臂打架，
   所以落哪一列用哪只手由 config.ARM_FOR_COL 决定；
6. 失败时尽力收尾（松爪 + 回位），不把棋子带走。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Tuple

import backend
import config
import errors

log = logging.getLogger(__name__)

SAFE_Z = config.ABOVE_BOARD_Z + 0.05

LEFT = "left"
RIGHT = "right"


class MotionError(RuntimeError):
    """一次运动没做完。"""


# 本地维护的位姿估计：初始按安全位算，每次移动成功后更新。
# 用它代替「查当前位姿」的接口，避免依赖真机上不一定存在的 get_pose。
_LAST = {LEFT: tuple(config.HOME_LEFT), RIGHT: tuple(config.HOME_RIGHT)}


def last_pose(arm: str) -> Tuple[float, float, float]:
    return _LAST[arm]


def arm_for_cell(row: int, col: int) -> str:
    return config.ARM_FOR_COL.get(col, RIGHT)


async def _call(name: str, args: dict, timeout: float = config.CALL_TIMEOUT_SEC) -> dict:
    try:
        data, _ = await backend.get_backend().call(name, args, timeout)
        return data
    except errors.BackendError as exc:
        log.error("动作 %s 失败：%s", name, exc)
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

    if cz < SAFE_Z:                       # ① 只抬 z，不动 x/y
        await _move(arm_name, cx, cy, SAFE_Z, config.V_ASCEND)

    if z >= SAFE_Z:                       # 目标本来就高，直接过去
        await _move(arm_name, x, y, z, config.V_TRANSLATE)
    else:
        await _move(arm_name, x, y, SAFE_Z, config.V_TRANSLATE)
        await _move(arm_name, x, y, z, config.V_DESCEND)
        await asyncio.sleep(0.5)          # 下降后停稳再夹/放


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


async def pickup_piece(arm_name: str = RIGHT) -> None:
    """取子：开爪 → 到取子点上方 → 慢降 → 夹 → 抬回安全高度。"""
    px, py, pz = config.PIECE_PICKUP
    grasp_z = pz + config.PICKUP_GRASP_DZ

    await gripper_open(arm_name)
    await safe_move_to(arm_name, px, py, grasp_z)
    await gripper_close(arm_name)
    cx, cy, _ = _LAST[arm_name]
    await _move(arm_name, cx, cy, max(pz + 0.06, SAFE_Z), config.V_ASCEND)
    await asyncio.sleep(0.3)


async def place_piece(arm_name: str, row: int, col: int) -> None:
    """放子：到格子上方 → 慢降 → 松爪 → 抬回安全高度。"""
    cx, cy, cz = config.CELL_CENTERS[(row, col)]
    place_z = cz + config.PLACE_Z_OFFSET

    await safe_move_to(arm_name, cx, cy, place_z)
    await gripper_open(arm_name)
    await _move(arm_name, cx, cy, SAFE_Z, config.V_ASCEND)
    await asyncio.sleep(0.3)


async def _recover() -> None:
    """出错时的收尾：先松爪，再回安全位。都不保证成功。"""
    try:
        await gripper_open(RIGHT)
        await gripper_open(LEFT)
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

    arm_name = arm_for_cell(row, col)

    log.info("用 %s 臂取子", arm_name)
    try:
        await pickup_piece(arm_name)
    except MotionError as exc:
        log.error("取子失败：%s", exc)
        await _recover()
        return False

    log.info("用 %s 臂放到 (%s,%s)", arm_name, row, col)
    try:
        await place_piece(arm_name, row, col)
    except MotionError as exc:
        log.error("放置失败：%s", exc)
        await _recover()
        return False

    log.info("回安全位")
    if not await go_home():
        log.error("回位不完整，请人工确认手臂状态")
        return False
    return True
