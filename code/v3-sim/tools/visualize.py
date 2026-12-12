#!/usr/bin/env python3
"""把虚拟硬件画出来看：俯视 + 侧视 + 相机画面，一张图三块。

    python tools/visualize.py                 # 输出 assets/virtual_hardware_view.png
    python tools/visualize.py --out out.png

注意：仿真本身**不渲染**（决策和碰撞只用几何算），这里纯粹是给人看的示意图。
第三块「相机画面」是按 config 的相机模型把棋子投到像素上，所以它同时也是
「视觉会不会把格子认错」的可视化。
"""

from __future__ import annotations

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import config
from sim import world

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    raise SystemExit("需要 Pillow：python -m pip install Pillow")

W, H = 1680, 620
BG = (24, 24, 32)
FG = (232, 232, 240)
DIM = (120, 120, 140)
GRID = (52, 54, 72)
RED = (255, 77, 90)
BLUE = (77, 163, 255)
ARM = (255, 190, 90)
ARM2 = (150, 255, 200)
CAM = (200, 140, 255)

# 画一张示意图用的场景（和 sim 的物理无关，只是挑几个有代表性的位姿）
SCENE_PIECES = [  # (owner, row, col)
    (1, 0, 0), (1, 1, 1), (2, 2, 2),
]
LEFT_POSE = (0.40, -0.10, 0.12)      # 左臂悬在 (0,0) 上方
RIGHT_POSE = tuple(config.HOME_RIGHT)


def _font(size: int):
    for name in ("msyh.ttc", "simhei.ttf", "simsun.ttc", "DejaVuSans.ttf"):
        for base in (r"C:\Windows\Fonts", "/usr/share/fonts/truetype/dejavu", ""):
            p = pathlib.Path(base) / name if base else pathlib.Path(name)
            try:
                return ImageFont.truetype(str(p), size), True
            except Exception:
                continue
    return ImageFont.load_default(), False


F_SMALL, CJK = _font(16)
F_MID, _ = _font(20)
F_TITLE, _ = _font(26)


def label(draw, xy, cn: str, en: str, font=None, fill=FG):
    draw.text(xy, cn if CJK else en, font=font or F_SMALL, fill=fill)


def cell_pieces():
    out = {}
    for owner, r, c in SCENE_PIECES:
        out[(r, c)] = owner
    return out


# ---------------------------------------------------------------------------
# 块一：俯视（x 向右、y 向上）
# ---------------------------------------------------------------------------

def draw_top(draw, x0: int, y0: int, w: int, h: int) -> None:
    xmin, xmax = -0.12, 0.62
    ymin, ymax = -0.34, 0.34
    s = min(w / (xmax - xmin), h / (ymax - ymin))

    def P(x, y):
        return (x0 + (x - xmin) * s, y0 + h - (y - ymin) * s)

    draw.rectangle([x0, y0, x0 + w, y0 + h], outline=GRID)
    label(draw, (x0 + 12, y0 + 8), "① 俯视（世界坐标 x-y，单位 mm）",
          "1. top view (x right, y up)", F_MID)

    # 棋盘外沿
    bx0, bx1 = config.SIM_VIEW_X
    by0, by1 = config.SIM_VIEW_Y
    draw.rectangle([P(bx0, by1), P(bx1, by0)], outline=DIM, width=2)

    # 九格 + 棋子
    pieces = cell_pieces()
    for cell, center in config.CELL_CENTERS.items():
        cx, cy, _ = center
        hx, hy = config.BOARD_DX / 2, config.BOARD_DY / 2
        draw.rectangle([P(cx - hx, cy + hy), P(cx + hx, cy - hy)], outline=GRID)
        row, col = cell
        draw.text((P(cx, cy)[0] - 12, P(cx, cy)[1] - 8),
                  f"{'ABC'[row]}{col + 1}", font=F_SMALL, fill=DIM)
        if cell in pieces:
            r = config.PIECE_RADIUS * s
            px, py = P(cx, cy)
            color = RED if pieces[cell] == 1 else BLUE
            draw.ellipse([px - r, py - r, px + r, py + r], fill=color)

    # 取子点
    px, py, _ = config.PIECE_PICKUP
    sx, sy = P(px, py)
    draw.ellipse([sx - 6, sy - 6, sx + 6, sy + 6], outline=ARM, width=2)
    label(draw, (sx + 10, sy - 8), "取子区 PIECE_PICKUP", "supply")

    # 两条臂（俯视只看得到投影）
    for arm_name, shoulder, pose, color in (
            ("left", tuple(config.SIM_SHOULDER_LEFT), LEFT_POSE, ARM2),
            ("right", tuple(config.SIM_SHOULDER_RIGHT), RIGHT_POSE, ARM)):
        elbow = world.ik_elbow(shoulder, pose, config.SIM_LINK1, config.SIM_LINK2)
        pts = [P(shoulder[0], shoulder[1])]
        if elbow:
            pts.append(P(elbow[0], elbow[1]))
        pts.append(P(pose[0], pose[1]))
        draw.line(pts, fill=color, width=4)
        for pt in pts[:-1]:
            draw.ellipse([pt[0] - 4, pt[1] - 4, pt[0] + 4, pt[1] + 4], fill=color)
        draw.ellipse([pts[-1][0] - 7, pts[-1][1] - 7, pts[-1][0] + 7, pts[-1][1] + 7],
                     outline=color, width=3)
        label(draw, (pts[0][0] + 8, pts[0][1] - 20), f"{arm_name} 臂", f"{arm_name} arm", fill=color)

    # 相机位置 + 视野
    cam = config.SIM_CAMERA_POS
    cs = P(cam[0], cam[1])
    for corner in ((bx0, by1), (bx1, by1), (bx1, by0), (bx0, by0)):
        draw.line([cs, P(*corner)], fill=CAM, width=1)
    draw.ellipse([cs[0] - 9, cs[1] - 9, cs[0] + 9, cs[1] + 9], outline=CAM, width=3)
    label(draw, (cs[0] + 14, cs[1] + 4), "相机 SIM_CAMERA_POS", "camera", fill=CAM)


# ---------------------------------------------------------------------------
# 块二：侧视（x 向右、z 向上）——看高度关系
# ---------------------------------------------------------------------------

def draw_side(draw, x0: int, y0: int, w: int, h: int) -> None:
    xmin, xmax = -0.12, 0.62
    zmin, zmax = -0.02, 0.42
    s = min(w / (xmax - xmin), h / (zmax - zmin))

    def P(x, z):
        return (x0 + (x - xmin) * s, y0 + h - (z - zmin) * s)

    draw.rectangle([x0, y0, x0 + w, y0 + h], outline=GRID)
    label(draw, (x0 + 12, y0 + 8), "② 侧视（x-z，看高度）",
          "2. side view (height)", F_MID)

    # 桌面、棋盘
    draw.line([P(xmin, 0), P(xmax, 0)], fill=DIM, width=3)
    label(draw, (x0 + 16, P(xmin, 0)[1] + 4), "桌面 z=0", "table z=0", fill=DIM)
    bx0, bx1 = config.SIM_VIEW_X
    draw.rectangle([P(bx0, config.BOARD_TOP_Z), P(bx1, 0)], outline=DIM, width=2)
    label(draw, (P(bx0, config.BOARD_TOP_Z)[0], P(bx0, config.BOARD_TOP_Z)[1] - 22),
          "棋盘", "board")

    # 棋子（侧视是竖条）
    for owner, r, c in SCENE_PIECES:
        cx, cy, _ = config.CELL_CENTERS[(r, c)]
        half = config.PIECE_RADIUS
        top = config.BOARD_PIECE_Z + config.PIECE_HEIGHT / 2
        bot = config.BOARD_PIECE_Z - config.PIECE_HEIGHT / 2
        draw.rectangle([P(cx - half, top), P(cx + half, bot)],
                       fill=RED if owner == 1 else BLUE)

    # 顶部松爪点
    release = config.BOARD_TOP_Z + config.PLACE_Z_OFFSET
    draw.line([P(xmin, release), P(xmax, release)], fill=(90, 90, 120), width=1)
    label(draw, (x0 + 16, P(xmin, release)[1] - 20),
          f"松爪高度 {release * 1000:.0f}mm（PLACE_Z_OFFSET={config.PLACE_Z_OFFSET * 1000:.0f}mm）",
          "release height", fill=(150, 150, 180))

    # 平移安全高度
    draw.line([P(xmin, config.ABOVE_BOARD_Z), P(xmax, config.ABOVE_BOARD_Z)],
              fill=(120, 170, 120), width=1)
    label(draw, (x0 + 16, P(xmin, config.ABOVE_BOARD_Z)[1] - 20),
          f"平移高度 {config.ABOVE_BOARD_Z * 1000:.0f}mm（ABOVE_BOARD_Z）",
          "travel height", fill=(140, 200, 140))

    # 手臂：左臂悬在棋盘上方，右臂在安全位
    for arm_name, shoulder, pose, color in (
            ("left", tuple(config.SIM_SHOULDER_LEFT), LEFT_POSE, ARM2),
            ("right", tuple(config.SIM_SHOULDER_RIGHT), RIGHT_POSE, ARM)):
        elbow = world.ik_elbow(shoulder, pose, config.SIM_LINK1, config.SIM_LINK2)
        pts = [P(shoulder[0], shoulder[2])]
        if elbow:
            pts.append(P(elbow[0], elbow[2]))
        pts.append(P(pose[0], pose[2]))
        draw.line(pts, fill=color, width=4)
        for pt in pts[:-1]:
            draw.ellipse([pt[0] - 4, pt[1] - 4, pt[0] + 4, pt[1] + 4], fill=color)
        label(draw, (pts[-1][0] + 6, pts[-1][1] - 18),
              f"{arm_name} 末端 z={pose[2] * 1000:.0f}mm", f"{arm_name} tcp", fill=color)


# ---------------------------------------------------------------------------
# 块三：相机画面（像素 + 九格分割）
# ---------------------------------------------------------------------------

def draw_camera(img: Image.Image, x0: int, y0: int, w: int, h: int) -> None:
    cw, ch = config.SIM_IMAGE_SIZE
    pad = 10
    scale = min((w - 2 * pad) / cw, (h - 2 * pad - 30) / ch)
    sw, sh = int(cw * scale), int(ch * scale)
    rect = (x0 + pad, y0 + 40, x0 + pad + sw, y0 + 40 + sh)

    draw = ImageDraw.Draw(img)
    label(draw, (x0 + 12, y0 + 8), "③ 相机画面（投影后，{0}×{1}）".format(cw, ch),
          "3. camera frame", F_MID)
    draw.rectangle(rect, fill=(12, 12, 18), outline=GRID)

    def P(px, py):
        return (rect[0] + px * scale, rect[1] + py * scale)

    # 九格分割线（和 vision.cell_rects 的九等分一致）
    for i in (1, 2):
        draw.line([P(cw * i / 3, 0), P(cw * i / 3, ch)], fill=GRID)
        draw.line([P(0, ch * i / 3), P(cw, ch * i / 3)], fill=GRID)

    # 格子名：注意 row 的方向由 PIXEL_ROW0_AT_BOTTOM 决定
    for row in range(3):
        for col in range(3):
            row_px = (2 - row) if config.PIXEL_ROW0_AT_BOTTOM else row
            cx = cw * (col + 0.5) / 3
            cy = ch * (row_px + 0.5) / 3
            draw.text((P(cx, cy)[0] - 12, P(cx, cy)[1] - 8),
                      f"{'ABC'[row]}{col + 1}", font=F_SMALL, fill=DIM)

    # 棋子投影
    for owner, r, c in SCENE_PIECES:
        cx, cy, _ = config.CELL_CENTERS[(r, c)]
        px, py = world.project_to_pixel((cx, cy, config.BOARD_PIECE_Z))
        rr = 9
        draw.ellipse([P(px, py)[0] - rr, P(px, py)[1] - rr,
                      P(px, py)[0] + rr, P(px, py)[1] + rr],
                     fill=RED if owner == 1 else BLUE)

    label(draw, (x0 + 12, rect[3] + 6),
          "row0 在画面" + ("下" if config.PIXEL_ROW0_AT_BOTTOM else "上")
          + "（PIXEL_ROW0_AT_BOTTOM）",
          "row0 at bottom" if config.PIXEL_ROW0_AT_BOTTOM else "row0 at top", fill=DIM)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="画虚拟硬件的示意图")
    parser.add_argument("--out", default="../../assets/virtual_hardware_view.png")
    args = parser.parse_args(argv)

    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)

    title = (f"虚拟硬件示意 —— 棋盘 {config.BOARD_DX * 1000:.0f}×{config.BOARD_DY * 1000:.0f}mm，"
             f"臂长 {config.SIM_LINK1 * 1000:.0f}+{config.SIM_LINK2 * 1000:.0f}mm，"
             f"安全高度 {config.ABOVE_BOARD_Z * 1000:.0f}mm")
    label(draw, (38, 22), title, "virtual hardware layout", F_TITLE)

    draw_top(draw, 20, 70, 520, 520)
    draw_side(draw, 560, 70, 520, 520)
    draw_camera(img, 1100, 70, 560, 520)

    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    print(f"写好了：{out.resolve()}  ({W}×{H})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
