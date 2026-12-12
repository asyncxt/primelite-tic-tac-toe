"""棋盘视觉识别：PhysBrain 定位 + 逐格裁剪 + 棋局自检。

第一版为什么必然是错的：
  read_board() 对 9 个格子各调一次 pb_locate 查「红圆柱」，但 pb_locate 返回的是
  「整张图里那个物体的坐标」，它不回答「这一格有没有」；_point_in_cell 又直接
  return True，于是第一格必中，board 被写满错误值，AI 对着假棋盘下棋。

现在的做法：
  VISION_MODE = "roi"（默认）——把画面按 9 格裁开，每张小图单独问「这里有红棋吗」
  「这里有蓝棋吗」。小图里最多只有一枚棋子，单目标接口才成立。
  VISION_MODE = "single"——整图只问红蓝各一次，只适合确认「每种颜色最多一枚」的场景，
  速度快 9 倍，但真实对局会漏子，别当默认。

  两种模式读完都跑一遍 game_logic.is_legal()，自洽不了就明确报「这次读数不可信」，
  让主循环停下来，而不是继续动机械臂。
"""

from __future__ import annotations

import asyncio
import base64
import logging
import pathlib
import shutil
import tempfile
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import backend
import config
import errors
import game_logic

log = logging.getLogger(__name__)

RED_TARGET = "the red cylinder"
BLUE_TARGET = "the blue cylinder"


@dataclass
class BoardRead(game_logic.ReadResult):
    """一次读数（结构定义在 game_logic.ReadResult，这里只是给视觉侧一个顺手的名字）。"""


def _robot():
    """相机在机器人那头，所以走同一个后端（真机 MCP 或虚拟硬件）。"""
    return backend.get_backend()


def _physbrain():
    import mcpclient            # 只有真机模式才需要，延迟导入

    return mcpclient.get_client(config.PHYSBRAIN_MCP_URL,
                                config.PHYSBRAIN_MCP_TOKEN, "physbrain")


# ---------------------------------------------------------------------------
# 取图
# ---------------------------------------------------------------------------

def _image_block(res) -> Optional[Any]:
    for block in getattr(res, "content", None) or []:
        btype = getattr(block, "type", None)
        mime = getattr(block, "mimeType", None) or getattr(block, "mime_type", "") or ""
        if btype == "image" or "image" in mime:
            return block
    return None


async def capture_image(save_path: Optional[str] = None) -> str:
    """拍一张当前画面存成文件。默认写系统临时目录（第一版写死 /tmp，Windows 上会炸）。

    虚拟硬件不出图，走这里会明确报错 —— 那种模式请用 read_board() 的几何分支。
    """
    res = await _robot().call_raw("get_camera_image", {}, timeout=config.CALL_TIMEOUT_SEC)
    block = _image_block(res)
    if block is None:
        raise RuntimeError("get_camera_image 没返回图片内容块")
    data = getattr(block, "data", None)
    if not data:
        raise RuntimeError("get_camera_image 的图片内容为空")
    raw = base64.b64decode(data)

    if save_path is None:
        fd, save_path = tempfile.mkstemp(prefix="ttt_board_", suffix=".jpg")
        import os
        os.close(fd)
    pathlib.Path(save_path).write_bytes(raw)
    log.debug("取图 %s（%d 字节）", save_path, len(raw))
    return save_path


# ---------------------------------------------------------------------------
# PhysBrain 定位
# ---------------------------------------------------------------------------

def _parse_points(data: dict) -> List[Tuple[float, float]]:
    """兼容几种常见返回写法，尽量把像素坐标全挖出来。"""
    points: List[Tuple[float, float]] = []
    for key in ("points", "point_pixels", "point", "center_pixels",
                "center", "pixel", "locations", "results"):
        value = data.get(key)
        if value is None:
            continue
        if isinstance(value, dict):
            x = value.get("x", value.get("u"))
            y = value.get("y", value.get("v"))
            if x is not None and y is not None:
                points.append((float(x), float(y)))
        elif isinstance(value, (list, tuple)):
            if len(value) >= 2 and all(isinstance(v, (int, float)) for v in value[:2]):
                points.append((float(value[0]), float(value[1])))
            else:
                for item in value:
                    if isinstance(item, dict):
                        x = item.get("x", item.get("u"))
                        y = item.get("y", item.get("v"))
                        if x is not None and y is not None:
                            points.append((float(x), float(y)))
    return points


async def locate(image_path: str, target: str) -> List[Tuple[float, float]]:
    """调一次 pb_locate，返回候选像素坐标列表（可能为空）。"""
    try:
        b64 = base64.b64encode(pathlib.Path(image_path).read_bytes()).decode()
    except OSError as exc:
        raise RuntimeError(f"读不到待识别的图 {image_path}：{exc}") from exc

    last_exc: Optional[Exception] = None
    for attempt in range(2):
        try:
            data, raw = await _physbrain().call(
                "pb_locate",
                {"image_base64": b64, "target": target},
                timeout=config.CALL_TIMEOUT_SEC,
            )
            break
        except errors.BackendError as exc:
            last_exc = exc
            log.warning("pb_locate(%s) 第 %d 次失败：%s", target, attempt + 1, exc)
            await asyncio.sleep(0.5)
    else:
        raise RuntimeError(f"pb_locate({target}) 连续失败：{last_exc}")

    if data.get("found") is False:
        return []
    points = _parse_points(data)
    if not points:
        log.debug("pb_locate(%s) 没有坐标字段，原始返回：%s", target, raw[:200])
    return points


# ---------------------------------------------------------------------------
# 像素 → 格子
# ---------------------------------------------------------------------------

def _image_size(image_path: str) -> Optional[Tuple[int, int]]:
    try:
        from PIL import Image
    except ImportError:
        log.warning("没装 Pillow，无法裁剪/读尺寸；请 pip install Pillow 或填 CELL_PIXEL_ROIS")
        return None
    try:
        with Image.open(image_path) as img:
            return img.size
    except Exception as exc:
        log.warning("读图像尺寸失败：%s", exc)
        return None


def cell_rects(size: Tuple[int, int]) -> Dict[Tuple[int, int], Tuple[float, float, float, float]]:
    """9 个格子的像素矩形。有标定就用标定的，否则九等分。"""
    if config.CELL_PIXEL_ROIS:
        return {k: tuple(float(v) for v in rect) for k, rect in config.CELL_PIXEL_ROIS.items()}

    width, height = size
    rects = {}
    for row in range(3):
        for col in range(3):
            row_px = (2 - row) if config.PIXEL_ROW0_AT_BOTTOM else row
            rects[(row, col)] = (
                width * col / 3.0,
                height * row_px / 3.0,
                width * (col + 1) / 3.0,
                height * (row_px + 1) / 3.0,
            )
    return rects


def cell_of_point(point: Tuple[float, float],
                  rects: Dict[Tuple[int, int], Tuple[float, float, float, float]]
                  ) -> Optional[Tuple[int, int]]:
    x, y = point
    for cell, (x0, y0, x1, y1) in rects.items():
        if x0 <= x <= x1 and y0 <= y <= y1:
            return cell
    return None


def _crop(image_path: str, rect, out_path: str) -> Optional[str]:
    """裁出一格，四边各内缩一点，避免邻格的棋子渗进来。没有 Pillow 返回 None。"""
    try:
        from PIL import Image
    except ImportError:
        return None
    x0, y0, x1, y1 = rect
    inset = config.VISION_CROP_INSET
    dx = (x1 - x0) * inset
    dy = (y1 - y0) * inset
    box = (int(x0 + dx), int(y0 + dy), int(x1 - dx), int(y1 - dy))
    if box[2] <= box[0] or box[3] <= box[1]:
        return None
    with Image.open(image_path) as img:
        img.crop(box).save(out_path)
    return out_path


# ---------------------------------------------------------------------------
# 读棋盘
# ---------------------------------------------------------------------------

async def read_board(image_path: Optional[str] = None) -> BoardRead:
    if config.BACKEND == "sim":
        return await _read_sim()

    try:
        path = image_path or await capture_image()
    except Exception as exc:
        return BoardRead(reason=f"取图失败：{exc}")

    try:
        if config.VISION_MODE == "single":
            board, reason = await _read_single(path)
        else:
            board, reason = await _read_by_roi(path)
    except Exception as exc:
        return BoardRead(reason=f"识别出错：{exc}", image=path)

    if reason:
        return BoardRead(board, False, reason, path)

    legal, why = game_logic.is_legal(board)
    if not legal:
        return BoardRead(board, False, f"棋局不自洽：{why}", path)
    return BoardRead(board, True, "", path)


async def _read_sim() -> BoardRead:
    """虚拟硬件模式：不出图，直接拿场景里的几何坐标，但仍走 cell_of_point 的映射。

    这样测的就不只是「棋子在哪」，还包括「像素到格子的映射有没有反」——
    映射一拧，虚拟相机给的坐标就会被判到错误的格上，棋局立刻不自洽。
    """
    try:
        data, _ = await _robot().call("get_board_state", {})
    except errors.BackendError as exc:
        return BoardRead(reason=f"虚拟硬件取状态失败：{exc}")

    size = tuple(data.get("image_size") or config.SIM_IMAGE_SIZE)
    rects = cell_rects(size)                    # type: ignore[arg-type]
    board = game_logic.empty_board()

    for item in data.get("points", []):
        pixel = item.get("pixel") or (0.0, 0.0)
        cell = cell_of_point((float(pixel[0]), float(pixel[1])), rects)
        if cell is None:
            return BoardRead(board, False,
                             f"虚拟相机：有棋子的像素坐标 {pixel} 落在棋盘外")
        if board[cell[0]][cell[1]] != 0:
            return BoardRead(board, False, f"虚拟相机：{cell} 有两枚棋子（重叠）")
        board[cell[0]][cell[1]] = int(item.get("owner", 1))

    occluded = data.get("occluded") or []
    if occluded:
        return BoardRead(board, False,
                         f"虚拟相机：{len(occluded)} 枚棋子被手臂挡住，看不清")

    legal, why = game_logic.is_legal(board)
    if not legal:
        return BoardRead(board, False, f"棋局不自洽：{why}")
    return BoardRead(board, True)


async def _read_single(path: str) -> Tuple[List[List[int]], str]:
    """整图只问两次。只适合每种颜色最多一枚棋子。"""
    board = game_logic.empty_board()
    size = _image_size(path)
    if size is None:
        return board, "single 模式需要 Pillow 读图像尺寸，或改用 roi 模式"
    rects = cell_rects(size)

    for owner, target, name in ((game_logic.RED, RED_TARGET, "红棋"),
                                (game_logic.BLUE, BLUE_TARGET, "蓝棋")):
        points = await locate(path, target)
        if len(points) > 1:
            return board, (f"{name}返回了 {len(points)} 个坐标，single 模式处理不了，"
                           f"请用 roi 模式")
        if not points:
            continue
        cell = cell_of_point(points[0], rects)
        if cell is None:
            return board, f"{name}落在棋盘外（像素 {points[0][0]:.0f},{points[0][1]:.0f}）"
        if board[cell[0]][cell[1]] != 0:
            return board, f"{cell} 被判成两种颜色，映射或识别有问题"
        board[cell[0]][cell[1]] = owner
    return board, ""


async def _read_by_roi(path: str) -> Tuple[List[List[int]], str]:
    """逐格裁剪后单独识别：每张小图最多一枚棋子，单目标接口才成立。"""
    size = _image_size(path)
    if size is None:
        return game_logic.empty_board(), "roi 模式需要 Pillow（pip install Pillow）"
    rects = cell_rects(size)

    board = game_logic.empty_board()
    tmpdir = tempfile.mkdtemp(prefix="ttt_roi_")
    try:
        for (row, col), rect in rects.items():
            crop_path = str(pathlib.Path(tmpdir) / f"cell_{row}{col}.jpg")
            if _crop(path, rect, crop_path) is None:
                return board, f"裁剪第 {row},{col} 格失败（矩形太小或 Pillow 缺失）"

            # 小图里坐标是相对小图的，只要有点就说明这一格有东西
            for owner, target in ((game_logic.RED, RED_TARGET),
                                  (game_logic.BLUE, BLUE_TARGET)):
                points = await locate(crop_path, target)
                if not points:
                    continue
                if board[row][col] != 0:
                    return board, f"{row},{col} 同时检出红蓝两色，识别不可信"
                board[row][col] = owner
                log.debug("格 (%d,%d) = %d", row, col, owner)
                break   # 一格只放一枚，红优先
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return board, ""


async def close() -> None:
    await backend.aclose()
