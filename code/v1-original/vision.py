"""棋盘视觉识别：PhysBrain 定位 + OpenCV 棋盘状态判断。

依赖：
    mcp >= 1.8, httpx, numpy, Pillow
"""

from __future__ import annotations

import asyncio
import base64
import json
import pathlib
from dataclasses import dataclass
from io import BytesIO
from typing import List, Optional, Tuple

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from config import CELL_CENTERS

# ---------------------------------------------------------------------------
# 服务端点 & 鉴权
# ---------------------------------------------------------------------------
PHYSBRAIN_URL = "http://physbrain.example.internal:8824/mcp"
PHYSBRAIN_TOKEN = ""  # ← 原值已从公开仓库移除

MCP_URL = "http://127.0.0.1:8765/mcp"
MCP_TOKEN = ""  # ← 原值已从公开仓库移除（见 README「令牌」一节）


# ===================================================================
# PhysBrain 定位（一个物体名 → 像素坐标）
# ===================================================================

async def physbrain_locate(image_path: str, target: str) -> Optional[dict]:
    """调用 PhysBrain pb_locate，返回完整的 result dict 或 None。"""
    b64 = base64.b64encode(pathlib.Path(image_path).read_bytes()).decode()
    headers = {"Authorization": f"Bearer {PHYSBRAIN_TOKEN}"}
    async with httpx.AsyncClient(headers=headers, timeout=180) as client:
        async with streamable_http_client(PHYSBRAIN_URL, http_client=client) as st:
            async with ClientSession(st[0], st[1]) as session:
                await session.initialize()
                res = await session.call_tool(
                    "pb_locate",
                    {"image_base64": b64, "target": target},
                )
    text = res.content[0].text
    data = json.loads(text)
    if data.get("ok"):
        return data
    return None


# ===================================================================
# MCP 相机取图
# ===================================================================

async def capture_image(save_path: str = "/tmp/board.jpg") -> str:
    """通过 MCP get_camera_image 拍一张当前画面，保存为文件。"""
    headers = {"Authorization": f"Bearer {MCP_TOKEN}"}
    async with httpx.AsyncClient(headers=headers, timeout=180) as client:
        async with streamable_http_client(MCP_URL, http_client=client) as st:
            async with ClientSession(st[0], st[1]) as session:
                await session.initialize()
                res = await session.call_tool("get_camera_image", {})
    # 返回的是图片内容块
    for block in res.content:
        if hasattr(block, "mimeType") and "image" in block.mimeType:
            data = base64.b64decode(block.data)
            pathlib.Path(save_path).write_bytes(data)
            return save_path
    raise RuntimeError("get_camera_image 没有返回图片")


# ===================================================================
# 棋盘状态识别
# ===================================================================

@dataclass
class CellState:
    row: int
    col: int
    owner: int  # 0 = 空, 1 = 红, 2 = 蓝


async def read_board(image_path: str) -> List[List[int]]:
    """拍一张俯视图，用 PhysBrain 分 9 次定位每个格子里的棋子，返回 Board。

    策略：对棋盘上 9 个格子依次检查有无红圆柱 / 蓝圆柱。
    PhysBrain 每次只认一个目标，所以 9×2 = 最多 18 次调用。
    """
    board: List[List[int]] = [[0, 0, 0], [0, 0, 0], [0, 0, 0]]

    for (r, c) in [(r, c) for r in range(3) for c in range(3)]:
        # 先查红棋
        red = await physbrain_locate(image_path, "the red cylinder")
        if red and _point_in_cell(red["point_pixels"], r, c):
            board[r][c] = 1
            continue
        # 再查蓝棋
        blue = await physbrain_locate(image_path, "the blue cylinder")
        if blue and _point_in_cell(blue["point_pixels"], r, c):
            board[r][c] = 2
    return board


def _point_in_cell(px: dict, row: int, col: int) -> bool:
    """判断 PhysBrain 返回的像素坐标是否落在指定棋盘格内。

    TODO: 等相机标定后，用 9 个格子的像素 ROI 替换这个空壳。
    """
    # 占位：默认返回 True。标定后改为实际的像素区域判断。
    return True