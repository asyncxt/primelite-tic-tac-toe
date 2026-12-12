#!/usr/bin/env python3
"""在真机（或任意有相机的机器）上录一组棋盘的「图 + 定位结果」，供离线回放。

    python tools/record_frames.py --out ../assets/frames --n 6

每帧产出两个文件：
    frame_00.jpg    相机原图
    frame_00.json   {"image_size":[w,h], "detections":[{"owner":1,"pixel":[x,y]}, ...]}

录的时候尽量覆盖：空盘、中间一格、四个角、边界贴边、有一枚子被挡住。
有了这批样本，视觉链（裁剪 → 定位 → 映射 → 合法性）以后能在没机器人的电脑上反复验证
（见 tools/replay_frames.py）。
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import asyncio
import logging

import config
import vision

logging.basicConfig(level=logging.INFO, format="%(levelname)-7s %(message)s")


async def main_async(out: pathlib.Path, count: int) -> int:
    out.mkdir(parents=True, exist_ok=True)
    saved = 0
    for i in range(count):
        try:
            path = await vision.capture_image(str(out / f"frame_{i:02d}.jpg"))
        except Exception as exc:                      # noqa: BLE001
            print(f"第 {i} 帧取图失败：{exc}")
            break

        size = vision._image_size(path)
        detections = []
        for owner, target in ((1, vision.RED_TARGET), (2, vision.BLUE_TARGET)):
            try:
                points = await vision.locate(path, target)
            except Exception as exc:                  # noqa: BLE001
                print(f"第 {i} 帧定位 {target} 失败：{exc}")
                points = []
            for p in points:
                detections.append({"owner": owner, "pixel": [p[0], p[1]]})

        meta = {"image_size": list(size) if size else None,
                "detections": detections,
                "note": ""}
        (out / f"frame_{i:02d}.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"第 {i} 帧：{len(detections)} 个检出 → {out / f'frame_{i:02d}.json'}")
        saved += 1
        input("  摆好下一帧后按回车…") if i + 1 < count else None

    print(f"录了 {saved} 帧，放在 {out}")
    return 0 if saved else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="录棋盘样本")
    parser.add_argument("--out", default="frames", help="输出目录")
    parser.add_argument("--n", type=int, default=6, help="录几帧")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main_async(pathlib.Path(args.out), args.n)))
