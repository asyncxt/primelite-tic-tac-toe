"""机器人运动控制：通过 MCP 工具操作 Lite 双臂。

设计原则：
  1. 段间 0.3 s 停顿，避免连续指令叠出冲击。
  2. Z 向升降单独慢速（0.12/0.08），水平平移用中速（0.25）。
  3. 夹取前额外 0.5 s 停稳，防止抓偏。
  4. 每步都检查 ok，一旦失败立刻收回并报错。
"""

from __future__ import annotations

import asyncio
import json
from typing import Optional

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from config import (
    CELL_CENTERS,
    ABOVE_BOARD_Z,
    GRASP_Z_OFFSET,
    PIECE_PICKUP,
    HOME_LEFT,
    HOME_RIGHT,
)

MCP_URL = "http://127.0.0.1:8765/mcp"
MCP_TOKEN = ""  # ← 原值已从公开仓库移除（见 README「令牌」一节）

# ── 速度档位（越低越平缓） ──────────────────────────────────
V_TRANSLATE = 0.25   # 水平平移（不靠近物体时）
V_ASCEND    = 0.12   # 上提
V_DESCEND   = 0.08   # 下降（靠近物体/棋盘，最慢）


# ===================================================================
# 底层：会话复用 & 调用
# ===================================================================

_SESSION: Optional[tuple] = None  # (AsyncClient, ClientSession)


async def _get_session() -> ClientSession:
    global _SESSION
    if _SESSION is not None:
        return _SESSION[1]
    client = httpx.AsyncClient(
        headers={"Authorization": f"Bearer {MCP_TOKEN}"}, timeout=180)
    st = streamable_http_client(MCP_URL, http_client=client)
    await st.__aenter__()
    sess = ClientSession(st[0], st[1])
    await sess.initialize()
    _SESSION = (client, sess)
    return sess


async def close():
    global _SESSION
    if _SESSION:
        client, sess = _SESSION
        try:
            await sess.__aexit__(None, None, None)
        except Exception:
            pass
        try:
            await client.aclose()
        except Exception:
            pass
        _SESSION = None


def _pos(xy: tuple) -> dict:
    return {"x": xy[0], "y": xy[1], "z": xy[2]}


async def _call(name: str, args: dict) -> bool:
    try:
        sess = await _get_session()
        res = await sess.call_tool(name, args)
        text = res.content[0].text if res.content else "{}"
        data = json.loads(text) if text.strip().startswith("{") else {}
        return data.get("ok", True)
    except Exception:
        return False


async def _sleep(seconds: float = 0.3):
    await asyncio.sleep(seconds)


# ===================================================================
# 基本原子动作（每个调用自带停顿）
# ===================================================================

async def arm() -> bool:
    ok = await _call("arm", {"confirm": True})
    await _sleep(0.5)
    return ok


async def stop() -> bool:
    return await _call("stop", {})


async def _move_right(x: float, y: float, z: float, speed: float) -> bool:
    ok = await _call("move_pose_linear", {
        "arm": "right",
        "pose": {"x": x, "y": y, "z": z},
        "speed_scale": speed,
    })
    await _sleep()
    return ok


async def _move_left(x: float, y: float, z: float, speed: float) -> bool:
    ok = await _call("move_pose_linear", {
        "arm": "left",
        "pose": {"x": x, "y": y, "z": z},
        "speed_scale": speed,
    })
    await _sleep()
    return ok


async def gripper_right_open() -> bool:
    await _sleep(0.5)
    ok = await _call("gripper_open", {"arm": "right"})
    await _sleep(0.5)
    return ok


async def gripper_right_close() -> bool:
    await _sleep(0.5)
    ok = await _call("gripper_close", {"arm": "right"})
    await _sleep(0.5)
    return ok


# ===================================================================
# 高级动作（路径拆分 + 速度分层）
# ===================================================================

async def _safe_move_to(arm: str, x: float, y: float, z: float) -> bool:
    """三段式：升到安全高度 → 平移 → 慢降，避免刮碰。"""
    mover = _move_right if arm == "right" else _move_left

    # ① 提到安全高度
    ok = await mover(x, y, ABOVE_BOARD_Z + 0.05, V_ASCEND)
    if not ok: return False

    # ② 水平平移
    ok = ok and await mover(x, y, ABOVE_BOARD_Z + 0.05, V_TRANSLATE)
    if not ok: return False

    # ③ 下降到目标
    ok = ok and await mover(x, y, z, V_DESCEND)
    await _sleep(0.5)
    return ok


async def go_home() -> bool:
    hx, hy, hz = HOME_RIGHT
    ok = await _move_right(hx, hy, hz, V_TRANSLATE)
    ok = ok and await _move_left(*HOME_LEFT, V_TRANSLATE)
    await _sleep(0.3)
    return ok


async def pickup_piece() -> bool:
    """取棋子：伸到取棋区上方 → 慢降 → 夹 → 慢升。"""
    px, py, pz = PIECE_PICKUP
    safe_z = pz + 0.06
    grasp  = (px, py, pz - 0.005)

    ok = await gripper_right_open()
    if not ok: return False

    ok = ok and await _move_right(px, py, safe_z, V_TRANSLATE)
    ok = ok and await _move_right(*grasp, V_DESCEND)
    await _sleep(0.5)
    ok = ok and await gripper_right_close()
    ok = ok and await _move_right(px, py, safe_z, V_ASCEND)
    await _sleep(0.3)
    return ok


async def place_piece(row: int, col: int) -> bool:
    """放棋：到格子上方 → 慢降 → 松夹 → 慢升。"""
    cx, cy, cz = CELL_CENTERS[(row, col)]
    above = (cx, cy, ABOVE_BOARD_Z + 0.04)
    place = (cx, cy, cz + GRASP_Z_OFFSET)

    ok = await _move_right(*above, V_TRANSLATE)
    if not ok: return False

    ok = ok and await _move_right(*place, V_DESCEND)
    await _sleep(0.5)
    ok = ok and await gripper_right_open()
    ok = ok and await _move_right(*above, V_ASCEND)
    await _sleep(0.3)
    return ok


async def play_turn(row: int, col: int) -> bool:
    """完整一步棋：取子 → 放置 → 收回。"""
    print(f"  [动] 取子...")
    ok = await pickup_piece()
    if not ok:
        print("  ! 取子失败，收回")
        await go_home()
        return False

    print(f"  [动] 放到 ({row}, {col})...")
    ok = await place_piece(row, col)
    if not ok:
        print("  ! 放置失败，收回")
        await go_home()
        return False

    print(f"  [动] 收回...")
    await go_home()
    return True