#!/usr/bin/env python3
"""按伪代码脚本动机械臂。

    python tools/run_script.py demo.script --dry-run          # 只在仿真里算，不碰硬件
    python tools/run_script.py demo.script --dry-run --out trace.png
    python tools/run_script.py demo.script                    # 真跑（按 config.BACKEND）

--dry-run 做的事：把后端换成一个只记账的桩，同一套 motion 代码照跑，
路径、抬升、下降全部照原样算，只是没有一个字节发到机器上。
每行的执行结果和两条臂的途经点都会打出来，--out 再把轨迹画成图。
"""

from __future__ import annotations

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import config
import script_dsl

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    Image = None


BG = (24, 24, 32)
FG = (232, 232, 240)
DIM = (120, 120, 140)
GRID = (52, 54, 72)
ARM_COLOR = {"left": (150, 255, 200), "right": (255, 190, 90)}
PICKUP_COLOR = (255, 120, 200)


def _font(size: int):
    for name in ("msyh.ttc", "simhei.ttf", "simsun.ttc", "DejaVuSans.ttf"):
        for base in (r"C:\Windows\Fonts", "/usr/share/fonts/truetype/dejavu", ""):
            p = pathlib.Path(base) / name if base else pathlib.Path(name)
            try:
                return ImageFont.truetype(str(p), size)
            except Exception:
                continue
    return ImageFont.load_default()


# ---------------------------------------------------------------------------
# 画轨迹
# ---------------------------------------------------------------------------

def draw_trace(waypoints, out_path: str, title: str) -> str:
    W, H = 1520, 600
    pad, gap = 40, 40
    pw = (W - pad * 2 - gap) // 2
    ph = H - pad * 2
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    f_small, f_mid = _font(15), _font(19)

    # ---- 块一：俯视 ----
    x0, y0 = pad, pad
    xmin, xmax = -0.12, 0.62
    ymin, ymax = -0.34, 0.34
    s = min(pw / (xmax - xmin), ph / (ymax - ymin))

    def P(x, y):
        return (x0 + (x - xmin) * s, y0 + ph - (y - ymin) * s)

    d.rectangle([x0, y0, x0 + pw, y0 + ph], outline=GRID)
    d.text((x0 + 12, y0 + 8), "① 俯视 x-y（轨迹投影）", font=f_mid, fill=FG)

    bx0, bx1 = config.SIM_VIEW_X
    by0, by1 = config.SIM_VIEW_Y
    d.rectangle([P(bx0, by1), P(bx1, by0)], outline=DIM, width=2)
    for (r, c), (cx, cy, _) in config.CELL_CENTERS.items():
        hx, hy = config.BOARD_DX / 2, config.BOARD_DY / 2
        d.rectangle([P(cx - hx, cy + hy), P(cx + hx, cy - hy)], outline=GRID)
        tx, ty = P(cx, cy)
        d.text((tx - 11, ty - 8), f"{'ABC'[r]}{c + 1}", font=f_small, fill=DIM)

    px, py, _ = config.PIECE_PICKUP
    sx, sy = P(px, py)
    d.ellipse([sx - 6, sy - 6, sx + 6, sy + 6], outline=PICKUP_COLOR, width=2)
    d.text((sx + 10, sy - 8), "取子区", font=f_small, fill=PICKUP_COLOR)

    for arm, color in ARM_COLOR.items():
        pts = [P(x, y) for (x, y, _z) in waypoints[arm]]
        if not pts:
            continue
        d.line(pts, fill=color, width=2)
        for pt in pts:
            d.ellipse([pt[0] - 2, pt[1] - 2, pt[0] + 2, pt[1] + 2], fill=color)
        d.ellipse([pts[0][0] - 5, pts[0][1] - 5, pts[0][0] + 5, pts[0][1] + 5],
                  outline=color, width=2)
        d.ellipse([pts[-1][0] - 6, pts[-1][1] - 6, pts[-1][0] + 6, pts[-1][1] + 6],
                  fill=color)

    # ---- 块二：侧视 ----
    x0 = pad + pw + gap
    zmin, zmax = -0.02, 0.42
    s2 = min(pw / (xmax - xmin), ph / (zmax - zmin))

    def P2(x, z):
        return (x0 + (x - xmin) * s2, y0 + ph - (z - zmin) * s2)

    d.rectangle([x0, y0, x0 + pw, y0 + ph], outline=GRID)
    d.text((x0 + 12, y0 + 8), "② 侧视 x-z（看高度）", font=f_mid, fill=FG)
    d.line([P2(xmin, 0), P2(xmax, 0)], fill=DIM, width=3)
    d.text((x0 + 14, P2(xmin, 0)[1] + 3), "桌面 z=0", font=f_small, fill=DIM)
    d.rectangle([P2(bx0, config.BOARD_TOP_Z), P2(bx1, 0)], outline=DIM, width=2)

    release = config.BOARD_TOP_Z + config.PLACE_Z_OFFSET
    d.line([P2(xmin, release), P2(xmax, release)], fill=(90, 90, 120), width=1)
    d.text((x0 + 14, P2(xmin, release)[1] - 18),
           f"松爪高度 {release * 1000:.0f}mm", font=f_small, fill=(150, 150, 180))
    safe = config.ABOVE_BOARD_Z + 0.05
    d.line([P2(xmin, safe), P2(xmax, safe)], fill=(90, 90, 120), width=1)
    d.text((x0 + 14, P2(xmin, safe)[1] - 18),
           f"安全高度 {safe * 1000:.0f}mm", font=f_small, fill=(150, 150, 180))

    for arm, color in ARM_COLOR.items():
        pts = [P2(x, z) for (x, _y, z) in waypoints[arm]]
        if not pts:
            continue
        d.line(pts, fill=color, width=2)
        for pt in pts:
            d.ellipse([pt[0] - 2, pt[1] - 2, pt[0] + 2, pt[1] + 2], fill=color)

    # 图例
    lx = pad
    ly = H - 24
    for arm, color in ARM_COLOR.items():
        n = len(waypoints[arm])
        d.line([(lx, ly), (lx + 24, ly)], fill=color, width=3)
        d.text((lx + 30, ly - 8), f"{arm} 臂 {n} 个途经点", font=f_small, fill=color)
        lx += 210
    d.text((lx, ly - 8), title, font=f_small, fill=DIM)

    img.save(out_path)
    return out_path


# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    ap = argparse.ArgumentParser(description="按伪代码脚本动机械臂")
    ap.add_argument("script", help="脚本文件路径")
    ap.add_argument("--dry-run", action="store_true",
                    help="只在仿真里算，指令一个都不发出去")
    ap.add_argument("--out", default="", help="把轨迹画成 PNG 存到这里")
    args = ap.parse_args(argv)

    import logging
    logging.basicConfig(level=logging.INFO,
                        format="%(levelname)s %(name)s: %(message)s")

    try:
        steps = script_dsl.load(args.script)
    except script_dsl.ScriptError as exc:
        print(f"脚本有问题：{exc}")
        return 2
    except OSError as exc:
        print(f"读不到脚本：{exc}")
        return 2

    print(f"共 {len(steps)} 个动作" + ("（干跑）" if args.dry_run else ""))

    def echo(step):
        print(f"  [ok] 第{step.line_no}行  {step.raw}")

    try:
        rec = script_dsl.run(steps, on_step=echo, dry_run=args.dry_run)
    except script_dsl.ScriptError as exc:
        print(f"\n停住了：{exc}")
        return 1

    if args.dry_run:
        total = sum(len(v) for v in rec.waypoints.values())
        print(f"\n后端调用 {len(rec.calls)} 次，途经点 {total} 个")
        for arm, pts in rec.waypoints.items():
            if not pts:
                continue
            print(f"\n{arm} 臂轨迹：")
            for i, (x, y, z) in enumerate(pts, 1):
                print(f"  {i:2d}. x={x:+.3f} y={y:+.3f} z={z:+.3f}")

    if args.out:
        if Image is None:
            print("\n没装 Pillow，跳过画图：python -m pip install Pillow")
        else:
            path = draw_trace(rec.waypoints, args.out,
                              f"来自 {pathlib.Path(args.script).name}")
            print(f"\n轨迹图：{path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
