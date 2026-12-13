#!/usr/bin/env python3
"""示教打点：把手臂摆到位置，把点位记进 points.json。

    python tools/record_points.py --list                    # 看现有点位
    python tools/record_points.py --record board.1,1        # 摆好手臂，回车记录
    python tools/record_points.py --set board.1,1 500 0 240 # 直接写坐标（mm）
    python tools/record_points.py --shift 0 0 -10           # 整体下移 10mm（垫高了就反着来）
    python tools/record_points.py --from-corners            # 用四角推九格（最省事）

为什么要打点
------------
录制回放一动位置就废，因为轨迹焊死在关节空间。改成「点位 + 程序算动作」以后，
棋盘挪了、桌面换了，只要把九格点位重打一遍，动作一行都不用改。

--record 在真机上读当前关节角和末端位姿；替身模式下读不到真位置，会明确告诉你。
"""

from __future__ import annotations

import argparse
import asyncio
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import points as points_mod


def _print(pts: points_mod.Points) -> None:
    print(f"\n点位表：{len(pts.keys())} 个点")
    print(pts.format())
    problems = pts.check()
    if problems:
        print("\n有问题：")
        for p in problems:
            print("  -", p)
    else:
        print("\n必填点位齐全。")


async def _read_current_pose():
    """从后端读当前关节角 + 末端位姿。"""
    import robot_api
    backend = robot_api.StubBackend(quiet=True)
    await backend.connect()
    cart = backend.get_cart("left")
    joints = {j: await backend.get_joint("left", j) for j in points_mod.JOINTS}
    return cart, joints


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    ap = argparse.ArgumentParser(description="示教打点：写 points.json")
    ap.add_argument("--points", default="points.json")
    ap.add_argument("--list", action="store_true", help="列出点位")
    ap.add_argument("--record", metavar="KEY", help="记录当前位姿到 KEY")
    ap.add_argument("--set", nargs=4, metavar=("KEY", "X", "Y", "Z"), help="直接写坐标 mm")
    ap.add_argument("--shift", nargs=3, metavar=("DX", "DY", "DZ"), help="整体平移 mm")
    ap.add_argument("--from-corners", action="store_true",
                    help="用 board.0,0 / board.0,2 / board.2,0 三个点线性推其余六格")
    ap.add_argument("--note", default="", help="给这个点随手记一句")
    args = ap.parse_args(argv)

    path = args.points
    if not pathlib.Path(path).exists():
        print(f"找不到 {path}；先跑一次 flow.py 或者手工建一个")
        return 2
    pts = points_mod.Points.load(path)

    if args.list:
        _print(pts)
        return 0

    if args.shift:
        dx, dy, dz = (float(v) for v in args.shift)
        pts.offset_all(dx, dy, dz)
        pts.save(path)
        print(f"整体平移 ({dx:+.1f}, {dy:+.1f}, {dz:+.1f}) mm，已存回 {path}")
        _print(pts)
        return 0

    if args.set:
        key, x, y, z = args.set
        pts.set(key, points_mod.Point(float(x), float(y), float(z),
                                      note=args.note or "手写"))
        pts.save(path)
        print(f"{key} = ({x}, {y}, {z}) mm，已存回 {path}")
        return 0

    if args.record:
        cart, joints = asyncio.run(_read_current_pose())
        if not cart:
            print("读不到末端位姿。真机上要先把 Backend 接好（见 docs/接口替换说明.md）。")
            return 3
        x, y, z = cart
        pts.set(args.record, points_mod.Point(x, y, z, joints=joints,
                                              note=args.note or "示教"))
        pts.save(path)
        print(f"{args.record} = ({x:.1f}, {y:.1f}, {z:.1f}) mm，{len(joints)} 个关节角一起存了")
        return 0

    if args.from_corners:
        try:
            a = pts.cell(0, 0)          # row0 col0
            b = pts.cell(0, 2)          # 同一行，最右
            c = pts.cell(2, 0)          # 同一列，最远
        except KeyError as exc:
            print(f"推之前得先有三个角：{exc}")
            return 2
        for r in range(3):
            for col in range(3):
                t = r / 2.0
                s = col / 2.0
                pts.set(f"board.{r},{col}", points_mod.Point(
                    a.x + (c.x - a.x) * t,
                    a.y + (b.y - a.y) * s,
                    a.z + (c.z - a.z) * t,
                    gripper=a.gripper,
                    note="由三角推得",
                ))
        pts.save(path)
        print("九格已由三个角线性推出，存回", path)
        _print(pts)
        return 0

    _print(pts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
