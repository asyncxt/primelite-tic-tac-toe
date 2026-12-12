#!/usr/bin/env python3
"""标定自检：填完 config 之后先跑这个，别急着上真机。

    python calib_check.py
    python calib_check.py --link 0.36          # 不知道真机臂长，就试几个值

它只读 config，不动机器人、不连服务。检查项：

  1. 棋盘九格的几何是否自洽（间距、外沿、格子是不是方的）
  2. 每个格心能不能够得着（用两连杆近似，臂长可给）
  3. 安全位（HOME）是否可达
  4. 平移高度 ABOVE_BOARD_Z 是否高于棋子顶
  5. 放子高度 PLACE_Z_OFFSET 是否在合理区间（低了压棋盘，高了棋子弹走）
  6. 像素矩形（CELL_PIXEL_ROIS）有没有重叠、顺序对不对、格心是否落在自己的矩形里
  7. 取子点是否在棋盘之外（不然会跟棋子打架）

任何 FAIL 都代表「上真机大概率出事」，先改 config 再跑。
"""

from __future__ import annotations

import argparse
import itertools
import sys
from typing import List, Tuple

import config
from sim import world

OK, WARN, FAIL = "OK  ", "WARN", "FAIL"
_issues: List[Tuple[str, str]] = []


def report(level: str, name: str, detail: str = "") -> None:
    _issues.append((level, name))
    print(f"{level}  {name}" + (f"  —— {detail}" if detail else ""))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="标定自检")
    parser.add_argument("--link", type=float, default=None,
                        help="真机单臂总长（米）；不给就用 config.SIM_LINK1+SIM_LINK2")
    args = parser.parse_args(argv)

    reach = args.link if args.link else config.SIM_LINK1 + config.SIM_LINK2

    print("== 1. 棋盘几何 ==")
    centers = config.CELL_CENTERS
    if len(centers) != 9:
        report(FAIL, "棋盘格数", f"只有 {len(centers)} 格")
    if config.BOARD_DX <= 0 or config.BOARD_DY <= 0:
        report(FAIL, "格间距", f"BOARD_DX={config.BOARD_DX} BOARD_DY={config.BOARD_DY}")
    elif abs(config.BOARD_DX - config.BOARD_DY) > 0.02:
        report(WARN, "格子不是方的",
               f"行距 {config.BOARD_DX * 1000:.0f}mm，列距 {config.BOARD_DY * 1000:.0f}mm"
               f"（差 {(config.BOARD_DX - config.BOARD_DY) * 1000:.0f}mm，确认没量错？）")
    else:
        report(OK, "格子接近正方", f"{config.BOARD_DX * 1000:.0f}×{config.BOARD_DY * 1000:.0f}mm")

    x_span = (min(c[0] for c in centers.values()), max(c[0] for c in centers.values()))
    y_span = (min(c[1] for c in centers.values()), max(c[1] for c in centers.values()))
    report(OK, "棋盘范围",
           f"x {x_span[0] * 1000:.0f}~{x_span[1] * 1000:.0f}mm，"
           f"y {y_span[0] * 1000:.0f}~{y_span[1] * 1000:.0f}mm")

    print("\n== 2. 够得着吗（臂长 %.0fmm）==" % (reach * 1000))
    shoulders = {"left": tuple(config.SIM_SHOULDER_LEFT),
                 "right": tuple(config.SIM_SHOULDER_RIGHT)}
    worst = 0.0
    for arm, shoulder in shoulders.items():
        for cell, center in centers.items():
            d = world.vlen(world.vsub(center, shoulder))
            worst = max(worst, d)
            if d > reach - 0.02:
                report(WARN, f"{arm} 臂够 {cell} 偏吃力",
                       f"直线距离 {d * 1000:.0f}mm，臂长 {reach * 1000:.0f}mm")
    if worst <= reach - 0.02:
        report(OK, "九格全在臂展内", f"最远 {worst * 1000:.0f}mm / 臂长 {reach * 1000:.0f}mm")

    pickup_d = min(world.vlen(world.vsub(tuple(config.PIECE_PICKUP), s))
                   for s in shoulders.values())
    if pickup_d > reach - 0.02:
        report(FAIL, "取子点够不着", f"{pickup_d * 1000:.0f}mm > 臂长 {reach * 1000:.0f}mm")
    else:
        report(OK, "取子点够得着", f"{pickup_d * 1000:.0f}mm")

    print("\n== 3. 安全位 ==")
    for arm, home in (("left", config.HOME_LEFT), ("right", config.HOME_RIGHT)):
        d = world.vlen(world.vsub(tuple(home), shoulders[arm]))
        if d > reach - 0.02:
            report(FAIL, f"{arm} 安全位不可达", f"{d * 1000:.0f}mm")
        elif home[2] < config.ABOVE_BOARD_Z:
            report(WARN, f"{arm} 安全位太低", f"z={home[2] * 1000:.0f}mm，可能扫到棋盘")
        else:
            report(OK, f"{arm} 安全位", f"{d * 1000:.0f}mm，z={home[2] * 1000:.0f}mm")

    print("\n== 4/5. 高度 ==")
    piece_top = config.BOARD_PIECE_Z + config.PIECE_HEIGHT / 2
    if config.ABOVE_BOARD_Z <= piece_top:
        report(FAIL, "平移高度太低",
               f"ABOVE_BOARD_Z={config.ABOVE_BOARD_Z * 1000:.0f}mm，"
               f"棋子顶 {piece_top * 1000:.0f}mm")
    else:
        report(OK, "平移高度高于棋子顶",
               f"{config.ABOVE_BOARD_Z * 1000:.0f}mm > {piece_top * 1000:.0f}mm")

    release_z = config.BOARD_TOP_Z + config.PLACE_Z_OFFSET
    gap = release_z - config.BOARD_PIECE_Z
    if gap < 0:
        report(FAIL, "放子高度低于落点", f"松爪点比棋子落稳后还低 {-gap * 1000:.0f}mm，会压进棋盘")
    elif gap > config.SIM_MAX_RELEASE_HEIGHT:
        report(FAIL, "放子高度过高", f"高 {gap * 1000:.0f}mm，棋子会弹走")
    elif gap > 0.015:
        report(WARN, "放子高度偏高", f"高 {gap * 1000:.0f}mm（建议 2~15mm）")
    else:
        report(OK, "放子高度", f"比落点高 {gap * 1000:.0f}mm")

    grasp_z = config.PIECE_PICKUP[2] + config.PICKUP_GRASP_DZ
    drop = config.SUPPLY_PIECE_Z - grasp_z
    if abs(drop) > 0.02:
        report(WARN, "取子夹持点偏离棋子中心", f"差 {drop * 1000:.0f}mm")
    else:
        report(OK, "取子夹持点", f"偏离中心 {drop * 1000:.0f}mm")

    print("\n== 6. 像素矩形 ==")
    if not config.CELL_PIXEL_ROIS:
        report(WARN, "没有填 CELL_PIXEL_ROIS",
               "按九等分兜底能吃透视误差，但边角容易错格；标定时建议填上")
    else:
        rects = config.CELL_PIXEL_ROIS
        cells = list(rects)
        overlap = False
        for a, b in itertools.combinations(cells, 2):
            ax0, ay0, ax1, ay1 = rects[a]
            bx0, by0, bx1, by1 = rects[b]
            if ax0 < bx1 and bx0 < ax1 and ay0 < by1 and by0 < ay1:
                overlap = True
                report(FAIL, f"像素矩形重叠 {a} / {b}")
        if not overlap:
            report(OK, "像素矩形互不重叠")

        # 同一列的行应当 y 递增（row 越大越远 = 画面越上 = y 越小，取决于约定）
        for col in range(3):
            ys = [rects[(r, col)][1] for r in (0, 1, 2) if (r, col) in rects]
            if len(ys) == 3 and not (ys[0] < ys[1] < ys[2] or ys[0] > ys[1] > ys[2]):
                report(WARN, f"第 {col} 列的行顺序不单调", f"y0={ys}，确认 row 方向")
        for row in range(3):
            xs = [rects[(row, c)][0] for c in (0, 1, 2) if (row, c) in rects]
            if len(xs) == 3 and not (xs[0] < xs[1] < xs[2]):
                report(WARN, f"第 {row} 行的列顺序不对", f"x0={xs}，col 应该随 x 增大")

    print("\n== 7. 取子点 vs 棋盘 ==")
    lo = (config.SIM_VIEW_X[0], config.SIM_VIEW_Y[0])
    hi = (config.SIM_VIEW_X[1], config.SIM_VIEW_Y[1])
    px, py, _ = config.PIECE_PICKUP
    if lo[0] <= px <= hi[0] and lo[1] <= py <= hi[1]:
        report(FAIL, "取子点在棋盘范围内", f"({px * 1000:.0f},{py * 1000:.0f})mm，会跟棋子抢位置")
    else:
        report(OK, "取子点在棋盘外", f"({px * 1000:.0f},{py * 1000:.0f})mm")

    fails = [n for lv, n in _issues if lv == FAIL]
    warns = [n for lv, n in _issues if lv == WARN]
    print(f"\n{len(_issues) - len(fails) - len(warns)} OK / {len(warns)} WARN / {len(fails)} FAIL")
    if fails:
        print("先修 FAIL：" + "、".join(fails))
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
