"""虚拟相机：把虚拟场景画成一张真的图片（JPEG 字节）。

之前仿真里视觉是「直接给坐标」，那是偷懒——真机上视觉是**看图片**的，会漏、会挡、会把
坐标算在裁剪后的小图上。要让仿真真的能预测真机行为，就得让虚拟相机出图，让定位服务
去读图（见 `sim/physbrain.py`）。

所以这里只做一件最小的事：把棋子画成色块、把手臂画成灰条盖在上面。手臂挡住棋子
是**画上去的遮挡**，不是另外算的，这样「视觉被自己手臂挡住」就自然出现了。
"""

from __future__ import annotations

import io
import math
from typing import List, Optional, Tuple

import config
from sim import world

BG = (16, 16, 20)
TABLE = (34, 34, 40)
BOARD = (58, 58, 70)
GRID = (44, 44, 54)
ARM = (150, 152, 165)
RED = (214, 46, 58)
BLUE = (40, 108, 208)


def _px(point: Tuple[float, float, float], size: Tuple[int, int]) -> Tuple[float, float]:
    x, y = world.project_to_pixel(point)
    return x, y


def _radii(point: Tuple[float, float, float], radius: float,
           size: Tuple[int, int]) -> Tuple[float, float]:
    """世界里的半径 → 像素横/竖半径。

    注意投影是**换轴**的：世界 x 决定画面上下、世界 y 决定画面左右，
    而且两轴的比例不一样（棋盘在画面里不是正方形像素），所以圆会变成椭圆。
    """
    x0, y0 = _px((point[0] - radius, point[1], point[2]), size)
    x1, y1 = _px((point[0] + radius, point[1], point[2]), size)
    x2, y2 = _px((point[0], point[1] - radius, point[2]), size)
    x3, y3 = _px((point[0], point[1] + radius, point[2]), size)
    ry = max(1.0, abs(y1 - y0) / 2.0)
    rx = max(1.0, abs(x3 - x2) / 2.0)
    return rx, ry


def _radius(point: Tuple[float, float, float], radius: float,
            size: Tuple[int, int]) -> float:
    """粗一点的那个半径，给线条宽度用。"""
    return max(_radii(point, radius, size))


def render(robot, size: Optional[Tuple[int, int]] = None) -> bytes:
    """把当前场景画成 JPEG。robot 需要提供 pieces 和 arms（见 sim/robot.py）。"""
    try:
        from PIL import Image, ImageDraw
    except ImportError as exc:                       # pragma: no cover
        raise RuntimeError("虚拟相机需要 Pillow：python -m pip install Pillow") from exc

    size = tuple(size or config.SIM_IMAGE_SIZE)
    img = Image.new("RGB", size, BG)
    draw = ImageDraw.Draw(img)

    # 桌面（整幅铺开，留出深色背景的边）
    draw.rectangle([0, 0, size[0], size[1]], fill=TABLE)

    # 棋盘：四个角投出来成一个四边形
    lo = (config.SIM_VIEW_X[0], config.SIM_VIEW_Y[0], config.BOARD_TOP_Z)
    hi = (config.SIM_VIEW_X[1], config.SIM_VIEW_Y[1], config.BOARD_TOP_Z)
    corners = [_px((lo[0], lo[1], lo[2]), size), _px((hi[0], lo[1], lo[2]), size),
               _px((hi[0], hi[1], lo[2]), size), _px((lo[0], hi[1], lo[2]), size)]
    draw.polygon(corners, fill=BOARD)

    # 格线
    for i in range(1, 3):
        x = config.SIM_VIEW_X[0] + (config.SIM_VIEW_X[1] - config.SIM_VIEW_X[0]) * i / 3
        p0 = _px((x, config.SIM_VIEW_Y[0], config.BOARD_TOP_Z), size)
        p1 = _px((x, config.SIM_VIEW_Y[1], config.BOARD_TOP_Z), size)
        draw.line([p0, p1], fill=GRID, width=1)
        y = config.SIM_VIEW_Y[0] + (config.SIM_VIEW_Y[1] - config.SIM_VIEW_Y[0]) * i / 3
        p0 = _px((config.SIM_VIEW_X[0], y, config.BOARD_TOP_Z), size)
        p1 = _px((config.SIM_VIEW_X[1], y, config.BOARD_TOP_Z), size)
        draw.line([p0, p1], fill=GRID, width=1)

    # 棋子（先画，手臂后画 → 遮挡自然出现）
    for piece in robot.pieces:
        cx, cy = _px(piece.pos, size)
        rx, ry = _radii(piece.pos, config.PIECE_RADIUS, size)
        colour = RED if piece.owner == 1 else BLUE
        draw.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=colour)
        # 一点高光，模拟圆柱顶面
        draw.ellipse([cx - rx * 0.45, cy - ry * 0.55, cx + rx * 0.15, cy - ry * 0.15],
                     fill=tuple(min(255, c + 45) for c in colour))

    # 手臂：肩上肘末端，画成粗线；末端画夹爪
    for arm in robot.arms.values():
        elbow = arm.elbow() or world.lerp(arm.shoulder, arm.tcp, 0.5)
        pts = [_px(arm.shoulder, size), _px(elbow, size), _px(arm.tcp, size)]
        width = max(2, int(_radius(elbow, config.SIM_ARM_RADIUS, size) * 2))
        draw.line(pts, fill=ARM, width=width, joint="curve")
        gx, gy = _px(arm.tcp, size)
        grx, gry = _radii(arm.tcp, config.SIM_GRIPPER_VISUAL_RADIUS, size)
        draw.ellipse([gx - grx, gy - gry, gx + grx, gy + gry], fill=(196, 198, 210))

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()
