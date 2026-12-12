"""虚拟 PhysBrain 1.5：按《PhysBrain1.5 选手使用说明》的行为做一个内存版。

为什么要照着文档做，而不是继续「直接给坐标」：
  真机的视觉链是「出图 → pb_locate 指出一个点 → 换算成格子」。这里面有三处真会出错，
  而「直接给坐标」一个都测不出来：
    1. 一次调用只认**一个**目标（targets_per_call=1），一色多子时它只会指一个；
    2. 坐标是相对**你传进去的那张图**的，按格裁剪后是小图坐标；
    3. 找不到时**不抛异常**，而是返回 ok:false + reason（缺席判断是 best-effort）。

这里怎么做到的：虚拟相机（sim/camera.py）真的画一张图，这里的「模型」真的在图里找色块。
手臂盖住棋子就是盖住了——像素被灰条吃掉，模型也就找不到。行为和文档一致，不靠特判。

只实现文档里有的两个工具：pb_capabilities、pb_locate。没有多目标、没有场景描述
（文档写明 not_offered），所以仿真也不会假装支持。
"""

from __future__ import annotations

import base64
import io
import time
from typing import Dict, List, Optional, Tuple

MODEL = "physbrain1.5:8b"
NOT_OFFERED = {
    "scene_description": "不支持：自由描述无法逐次验收，端点刻意不开",
    "multi_object": "不支持：一次调用只返回一个目标（targets_per_call=1）",
    "step_planning": "不支持：定位归定位，规划归 agent",
    "action_chunks": "不支持：本端点不产生动作",
}

# 找色块的判据（和 sim/camera.py 画上去的颜色对应）
_RED_TEST = lambda r, g, b: r > 120 and r - g > 50 and r - b > 40      # noqa: E731
_BLUE_TEST = lambda r, g, b: b > 110 and b - r > 40 and b - g > 20     # noqa: E731


def capabilities() -> dict:
    """文档 3.1 的返回，字段一个不少。"""
    return {
        "ok": True,
        "service": "physbrain_mcp",
        "capability": {
            "name": "locate_object",
            "summary": "given one named object and an image, return where it is",
            "tool": "pb_locate",
            "outputs": ["normalised 0-1000 coordinate", "pixel coordinate",
                        "annotated image"],
        },
        "model": {"name": MODEL, "num_ctx": 16384, "reachable": True},
        "limits": {"max_concurrent": 1, "queue_wait_s": 20.0,
                   "max_image_mb": 12.0, "targets_per_call": 1},
        "not_offered": NOT_OFFERED,
        "tools": ["pb_capabilities", "pb_locate"],
    }


def _decode(image_base64: str) -> "object":
    from PIL import Image
    raw = image_base64.split(",", 1)[1] if image_base64.startswith("data:") else image_base64
    return Image.open(io.BytesIO(base64.b64decode(raw))).convert("RGB")


def _components(mask: List[List[bool]], w: int, h: int) -> List[Tuple[int, float, float]]:
    """4-邻域连通块 → [(像素数, cx, cy)]。图上就那么几个色块，直接 BFS。"""
    seen = [[False] * w for _ in range(h)]
    out = []
    for y in range(h):
        for x in range(w):
            if not mask[y][x] or seen[y][x]:
                continue
            stack = [(x, y)]
            seen[y][x] = True
            area = 0
            sx = sy = 0.0
            while stack:
                cx, cy = stack.pop()
                area += 1
                sx += cx
                sy += cy
                for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                    if 0 <= nx < w and 0 <= ny < h and mask[ny][nx] and not seen[ny][nx]:
                        seen[ny][nx] = True
                        stack.append((nx, ny))
            out.append((area, sx / area, sy / area))
    return out


def _annotate(img, point: Tuple[float, float]) -> str:
    """文档里那张标注图：在模型认为的位置画个点。返回 base64 PNG。"""
    try:
        from PIL import ImageDraw
    except ImportError:                     # pragma: no cover
        return ""
    copy = img.copy()
    draw = ImageDraw.Draw(copy)
    x, y = point
    r = 7
    draw.ellipse([x - r, y - r, x + r, y + r], outline=(255, 0, 0), width=2)
    draw.line([x - r - 4, y, x + r + 4, y], fill=(255, 0, 0))
    draw.line([x, y - r - 4, x, y + r + 4], fill=(255, 0, 0))
    buf = io.BytesIO()
    copy.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def locate(image_base64: str, target: str, *,
           min_area: int = 12, force_busy: int = 0) -> dict:
    """照着文档 3.2 的返回结构回答「这个目标在哪」。

    min_area 是「至少多少像素才算看见」——手臂挡住一部分时色块变小，小到阈值以下就当没看见，
    这正是文档说的「缺席判断是 best-effort」。
    """
    started = time.time()
    if force_busy > 0:
        return {"ok": False, "target": target,
                "reason": "service busy (1 concurrent per group), retry later",
                "retry_after_s": 0.05, "raw": "busy"}

    try:
        img = _decode(image_base64)
    except Exception as exc:                            # noqa: BLE001
        return {"ok": False, "target": target, "raw": "decode failed",
                "reason": f"image could not be decoded: {exc}"}

    w, h = img.size
    low = target.lower()
    if "red" in low:
        test = _RED_TEST
    elif "blue" in low:
        test = _BLUE_TEST
    else:
        return {"ok": False, "target": target, "raw": "not found",
                "reason": (f"the model reports '{target}' is not present in this image; "
                           "check the object name, or send a frame where it is actually visible")}

    # 缩到 160 宽再找（真模型也是先缩放编码；顺便让 BFS 快 16 倍）
    scale = 160.0 / w
    small = img.resize((160, max(1, int(h * scale))))
    sw, sh = small.size
    pixels = list(small.getdata())
    mask = [[test(*pixels[y * sw + x]) for x in range(sw)] for y in range(sh)]

    blobs = [b for b in _components(mask, sw, sh) if b[0] >= min_area]
    if not blobs:
        return {"ok": False, "target": target, "raw": "not found",
                "reason": (f"the model reports '{target}' is not present in this image; "
                           "check the object name, or send a frame where it is actually visible")}

    # 只返回一个点：取最大的一块（真模型也是挑最显眼的那个）
    area, cx, cy = max(blobs, key=lambda b: b[0])
    px = cx / scale
    py = cy / scale
    nx = px / w * 1000.0
    ny = py / h * 1000.0
    return {
        "ok": True,
        "target": target,
        "coordinate_space": "normalized_0_1000",
        "point_normalized": {"x": round(nx, 1), "y": round(ny, 1)},
        "point_pixels": {"x": round(px, 1), "y": round(py, 1)},
        "derived_from": "point",
        "image": {"width": w, "height": h},
        "raw": f"({nx:.0f}, {ny:.0f})",
        "model": MODEL,
        "latency_s": round(time.time() - started, 3),
        "queue_wait_s": 0.0,
        "prompt_tokens": 1083,
        "output_tokens": 11,
        "annotated_base64": _annotate(img, (px, py)),
        "blob_area_px": area,
        "candidates": len(blobs),        # 图里同色块有几个（文档不说，但调试时有用）
    }
