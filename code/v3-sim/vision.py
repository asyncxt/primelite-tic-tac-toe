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
import time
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
    """视觉定位服务。真机是另一个 MCP 端点，仿真是同一个内存对象（见 backend）。"""
    return backend.get_physbrain()


_CAPS: Optional[dict] = None


async def probe() -> dict:
    """调一次 pb_capabilities，确认服务在、能力符合预期。

    文档建议每个 session 第一次调用先跑它 —— 比猜"这服务还能干啥"快。
    """
    global _CAPS
    if _CAPS is not None:
        return _CAPS
    try:
        data, _ = await _physbrain().call("pb_capabilities", {},
                                          timeout=config.CALL_TIMEOUT_SEC)
    except errors.BackendError as exc:
        raise RuntimeError(f"pb_capabilities 调用失败：{exc}") from exc

    if not data.get("ok"):
        raise RuntimeError(f"pb_capabilities 返回异常：{data.get('reason') or data}")

    limits = data.get("limits") or {}
    if limits.get("targets_per_call", 1) != 1:
        log.warning("这个端点一次能定位 %s 个目标，和文档写的 1 不一致，确认后再用",
                    limits.get("targets_per_call"))
    log.info("PhysBrain：model=%s 并发=%s 单图上限=%sMB targets_per_call=%s",
             (data.get("model") or {}).get("name"),
             limits.get("max_concurrent"), limits.get("max_image_mb"),
             limits.get("targets_per_call"))
    _CAPS = data
    return data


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

    长边超过 config.PB_MAX_IMAGE_SIDE 就先缩小 —— 文档说更大不会更准、只会更慢，
    还可能被服务拒（上限 12MB）。缩小在**存盘前**做，这样后面算格子用的尺寸
    和送出去那张图始终是同一个，不会出现「坐标对不上图」。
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

    _shrink_in_place(save_path)
    return save_path


def _shrink_in_place(path: str) -> None:
    limit = config.PB_MAX_IMAGE_SIDE
    try:
        from PIL import Image
    except ImportError:
        return
    try:
        with Image.open(path) as img:
            w, h = img.size
            if max(w, h) <= limit:
                return
            scale = limit / max(w, h)
            img.resize((max(1, int(w * scale)), max(1, int(h * scale)),
                        ), Image.LANCZOS).save(path)
        log.info("图已从 %dx%d 缩到长边 %d 再送服务", w, h, limit)
    except Exception as exc:                 # noqa: BLE001
        log.warning("缩图失败，按原图送：%s", exc)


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


async def locate_raw(image_path: str, target: str) -> Tuple[dict, Optional[bytes]]:
    """调一次 pb_locate，返回（完整返回, 标注图字节）。

    照文档处理三件容易踩的事：
      - 失败不抛异常，是 ok:false + reason → 这里把 reason 原样带出去；
      - busy 时给 retry_after_s → 等一会儿重试，不丢请求；
      - 标注图是"模型到底看了哪"的唯一证据 → 按需存盘。
    """
    try:
        b64 = base64.b64encode(pathlib.Path(image_path).read_bytes()).decode()
    except OSError as exc:
        raise RuntimeError(f"读不到待识别的图 {image_path}：{exc}") from exc

    last: Optional[dict] = None
    for attempt in range(config.PB_RETRY_MAX + 1):
        try:
            res = await _physbrain().call_raw(
                "pb_locate",
                {"image_base64": b64, "target": target},
                timeout=config.CALL_TIMEOUT_SEC,
            )
        except errors.BackendError as exc:
            last = {"ok": False, "reason": str(exc), "raw": "transport"}
            log.warning("pb_locate(%s) 第 %d 次传输失败：%s", target, attempt + 1, exc)
            await asyncio.sleep(config.PB_RETRY_WAIT)
            continue

        data = _parse_result(res)
        if data.get("ok") is False:
            reason = str(data.get("reason", ""))
            wait = data.get("retry_after_s")
            if "busy" in reason.lower() and attempt < config.PB_RETRY_MAX:
                delay = float(wait) if isinstance(wait, (int, float)) else config.PB_RETRY_WAIT
                log.info("pb_locate 忙（%s），%.1fs 后重试", reason, delay)
                await asyncio.sleep(delay)
                last = data
                continue
        return data, _annotated_bytes(res)

    return last or {"ok": False, "reason": "pb_locate 连续失败"}, None


def _parse_result(res) -> dict:
    """MCP 结果 -> dict。取第一个 text 块当 JSON，解析不了就当成错误。"""
    import json
    for block in getattr(res, "content", None) or []:
        if getattr(block, "type", "text") != "text":
            continue
        text = getattr(block, "text", "") or ""
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return {"ok": False, "reason": f"pb_locate 返回不是 JSON：{text[:200]}",
                    "raw": text[:200]}
        if isinstance(data, dict):
            return data
    return {"ok": False, "reason": "pb_locate 没有返回文本内容块", "raw": "empty"}


def _annotated_bytes(res) -> Optional[bytes]:
    block = _image_block(res)
    if block is None:
        return None
    data = getattr(block, "data", None)
    if not data:
        return None
    try:
        return base64.b64decode(data)
    except Exception:                        # noqa: BLE001
        return None


def _save_annotated(image_bytes: Optional[bytes], target: str) -> None:
    if not image_bytes or not config.PB_ANNOTATED_DIR:
        return
    folder = pathlib.Path(config.PB_ANNOTATED_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%H%M%S")
    name = f"{stamp}_{target.replace(' ', '_').replace('/', '_')}.png"
    (folder / name).write_bytes(image_bytes)
    log.info("标注图已存：%s", folder / name)


async def locate(image_path: str, target: str) -> List[Tuple[float, float]]:
    """调一次 pb_locate，返回候选像素坐标列表（0 或 1 个）。

    文档写得清楚：一次调用只认一个目标，返回的是一个点。所以这里最多一个。
    """
    data, annotated = await locate_raw(image_path, target)
    _save_annotated(annotated, target)

    if data.get("ok") is False:
        reason = str(data.get("reason", ""))
        if "not present" in reason or "not found" in reason.lower() or not reason:
            log.debug("pb_locate(%s) 未找到：%s", target, reason)
            return []
        raise RuntimeError(f"pb_locate({target}) 失败：{reason}")

    if data.get("derived_from") == "bbox":
        log.info("pb_locate(%s) 退化成框中心（derived_from=bbox），可信度低", target)

    point = data.get("point_pixels")
    if isinstance(point, dict) and point.get("x") is not None:
        return [(float(point["x"]), float(point["y"]))]
    points = _parse_points(data)             # 兜底：别的写法也认
    if not points:
        log.debug("pb_locate(%s) 没有坐标字段，原始返回：%s", target, data.get("raw"))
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
    """读一次棋盘。真机和虚拟硬件走的是**同一条路**：出图 → 裁剪 → pb_locate → 格子。"""
    try:
        await probe()                      # 第一次先问服务能干什么（文档建议）
    except Exception as exc:               # noqa: BLE001
        return BoardRead(reason=f"定位服务不可用：{exc}")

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
