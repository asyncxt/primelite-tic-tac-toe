#!/usr/bin/env python3
"""离线回放：拿录好的样本验证「像素 → 格子 → 棋局」这条链，不需要机器人、不需要服务。

    python tools/replay_frames.py ../assets/replay_samples
    python tools/replay_frames.py ../assets/frames --verbose

它做的事和真机一模一样：
    json 里的 detections（像素坐标） → vision.cell_rects + cell_of_point → board
                                                              → game_logic.is_legal
所以只要这里对，真机上「映射反了 / 漏子 / 两子重合」这类错就会被同一套判定拦住。

退出码：全部帧合法 → 0，有一帧不自洽 → 1。
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
from typing import List, Tuple

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import config
import game_logic
import vision


def load_frames(folder: pathlib.Path) -> List[Tuple[str, dict]]:
    frames = []
    for path in sorted(folder.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            print(f"FAIL  {path.name}: JSON 坏了 —— {exc}")
            continue
        frames.append((path.name, data))
    return frames


def board_from_frame(data: dict) -> Tuple[List[List[int]], str]:
    size = data.get("image_size")
    if not size:
        return game_logic.empty_board(), "缺 image_size"
    rects = vision.cell_rects(tuple(size))          # type: ignore[arg-type]
    board = game_logic.empty_board()
    for det in data.get("detections", []):
        pixel = det.get("pixel") or det.get("point_pixels") or [0, 0]
        cell = vision.cell_of_point((float(pixel[0]), float(pixel[1])), rects)
        if cell is None:
            return board, f"有检出落在棋盘外：像素 {pixel}"
        if board[cell[0]][cell[1]] != 0:
            return board, f"{cell} 有两枚棋子（重叠）"
        board[cell[0]][cell[1]] = int(det.get("owner", 1))
    return board, ""


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="离线回放棋盘样本")
    parser.add_argument("folder", help="样本目录（含 *.json）")
    parser.add_argument("--verbose", action="store_true", help="打印每一帧的棋盘")
    args = parser.parse_args(argv)

    folder = pathlib.Path(args.folder)
    if not folder.is_dir():
        print(f"目录不存在：{folder}")
        return 2

    frames = load_frames(folder)
    if not frames:
        print(f"{folder} 里没有 *.json")
        return 2

    bad = 0
    for name, data in frames:
        board, reason = board_from_frame(data)
        if not reason:
            legal, why = game_logic.is_legal(board)
            if not legal:
                reason = f"棋局不自洽：{why}"
        if reason:
            bad += 1
            print(f"FAIL  {name} —— {reason}")
        else:
            print(f"OK    {name} —— {game_logic.count(board, 1)} 红 / "
                  f"{game_logic.count(board, 2)} 蓝")
        if args.verbose:
            print(game_logic.format_board(board))
            print()

    print(f"\n{len(frames) - bad}/{len(frames)} 帧合法"
          + ("" if not bad else "；不合法的帧说明映射或识别有问题，先别上真机"))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
