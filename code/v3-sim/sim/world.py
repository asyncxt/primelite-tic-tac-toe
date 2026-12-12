"""虚拟世界的几何：向量、距离、两连杆近似 IK、俯视相机投影。

都是近似模型。目的不是还原真机，而是让「够不着 / 撞桌面 / 压进棋盘 / 两臂打架 /
相机被手臂挡住」这几种物理错误在电脑上就能被触发出来。
"""

from __future__ import annotations

import math
from typing import Optional, Sequence, Tuple

import config

Vec = Tuple[float, float, float]

# 棋盘占据的长方体（含厚度）：手臂不能穿进去
BOARD_LO: Vec = (config.SIM_VIEW_X[0], config.SIM_VIEW_Y[0], 0.0)
BOARD_HI: Vec = (config.SIM_VIEW_X[1], config.SIM_VIEW_Y[1], config.BOARD_TOP_Z)

TABLE_Z: float = 0.0


# ---------------------------------------------------------------------------
# 向量
# ---------------------------------------------------------------------------

def vadd(a: Vec, b: Vec) -> Vec:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def vsub(a: Vec, b: Vec) -> Vec:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def vmul(a: Vec, k: float) -> Vec:
    return (a[0] * k, a[1] * k, a[2] * k)


def vdot(a: Vec, b: Vec) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def vlen(a: Vec) -> float:
    return math.sqrt(vdot(a, a))


def vnorm(a: Vec) -> Vec:
    n = vlen(a)
    return (a[0] / n, a[1] / n, a[2] / n) if n > 1e-9 else (0.0, 0.0, 0.0)


def lerp(a: Vec, b: Vec, t: float) -> Vec:
    return vadd(a, vmul(vsub(b, a), t))


def _clamp01(t: float) -> float:
    return 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)


# ---------------------------------------------------------------------------
# 距离
# ---------------------------------------------------------------------------

def point_segment_distance(p: Vec, a: Vec, b: Vec) -> float:
    ab = vsub(b, a)
    denom = vdot(ab, ab)
    t = 0.0 if denom < 1e-12 else _clamp01(vdot(vsub(p, a), ab) / denom)
    return vlen(vsub(p, vadd(a, vmul(ab, t))))


def segment_segment_distance(p1: Vec, q1: Vec, p2: Vec, q2: Vec,
                             samples: int = 20) -> float:
    """采样近似，够用了。"""
    best = float("inf")
    for i in range(samples + 1):
        p = lerp(p1, q1, i / samples)
        best = min(best, point_segment_distance(p, p2, q2))
    return best


def point_box_distance(p: Vec, lo: Vec, hi: Vec) -> float:
    dx = max(lo[0] - p[0], 0.0, p[0] - hi[0])
    dy = max(lo[1] - p[1], 0.0, p[1] - hi[1])
    dz = max(lo[2] - p[2], 0.0, p[2] - hi[2])
    return math.sqrt(dx * dx + dy * dy + dz * dz)


def inside_box(p: Vec, lo: Vec, hi: Vec) -> bool:
    return (lo[0] <= p[0] <= hi[0] and lo[1] <= p[1] <= hi[1]
            and lo[2] <= p[2] <= hi[2])


# ---------------------------------------------------------------------------
# 两连杆近似 IK
# ---------------------------------------------------------------------------

def ik_elbow(shoulder: Vec, target: Vec, l1: float, l2: float) -> Optional[Vec]:
    """返回肘关节位置；够不着返回 None。

    肘部往「上」偏（+z 方向），这样手臂看起来像人伸手，不会反折。
    """
    delta = vsub(target, shoulder)
    d = vlen(delta)
    if d < 1e-6:
        return None
    if d > l1 + l2 - 1e-6 or d < abs(l1 - l2) + 1e-6:
        return None

    u = vnorm(delta)
    up = (0.0, 0.0, 1.0)
    perp = vsub(up, vmul(u, vdot(up, u)))
    if vlen(perp) < 1e-6:                       # 目标是正上方/正下方
        alt = (1.0, 0.0, 0.0) if abs(u[0]) < 0.9 else (0.0, 1.0, 0.0)
        perp = vsub(alt, vmul(u, vdot(alt, u)))
    perp = vnorm(perp)

    a = (l1 * l1 - l2 * l2 + d * d) / (2.0 * d)
    h_sq = l1 * l1 - a * a
    h = math.sqrt(h_sq) if h_sq > 0 else 0.0
    return vadd(vadd(shoulder, vmul(u, a)), vmul(perp, h))


def reachable(shoulder: Vec, target: Vec) -> bool:
    return ik_elbow(shoulder, target, config.SIM_LINK1, config.SIM_LINK2) is not None


# ---------------------------------------------------------------------------
# 俯视相机
# ---------------------------------------------------------------------------

def project_to_pixel(p: Vec) -> Tuple[float, float]:
    """世界坐标 → 像素。画面上方是 x 更远，画面左侧是 y 更小。

    这条约定必须和 vision.cell_of_point + config.PIXEL_ROW0_AT_BOTTOM 对得上，
    对不上整局棋盘就会上下颠倒，所以虚拟相机故意按同一套假设算坐标，
    让「映射反了」这种错在电脑上就能暴露出来。
    """
    x0, x1 = config.SIM_VIEW_X
    y0, y1 = config.SIM_VIEW_Y
    fx = _clamp01((x1 - p[0]) / (x1 - x0))
    fy = _clamp01((p[1] - y0) / (y1 - y0))
    width, height = config.SIM_IMAGE_SIZE
    return fy * width, fx * height


def ray_blocked(start: Vec, end: Vec,
                blockers: Sequence[Tuple[Vec, float]],
                samples: int = 24) -> bool:
    """start（相机）到 end（目标）之间有没有被那些 (点, 半径) 挡住。"""
    for i in range(1, samples):
        p = lerp(start, end, i / samples)
        for center, radius in blockers:
            if vlen(vsub(p, center)) < radius:
                return True
    return False
