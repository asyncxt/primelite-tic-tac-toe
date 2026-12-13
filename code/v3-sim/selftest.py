#!/usr/bin/env python3
"""虚拟硬件的自检脚本：不用机器人、不用相机，逐条验物理错误会不会被抓出来。

    python selftest.py

每条打印 PASS/FAIL。它同时也是回归用例：以后改 config 里的坐标、高度、夹爪尺寸，
先跑这个，看有没有把“放子高度”“够不着”“遮挡”这些边界弄坏。
"""

from __future__ import annotations

import asyncio
import logging
import sys

import backend
import config
import errors
import game_logic
import motion
import vision

logging.basicConfig(level=logging.WARNING,
                    format="%(levelname)-7s %(name)s: %(message)s")

results = []


def mark(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  —— {detail}" if detail else ""))


async def expect_error(coro, keyword: str) -> tuple[bool, str]:
    try:
        await coro
    except errors.BackendError as exc:
        msg = str(exc)
        return (keyword in msg), msg
    except Exception as exc:                       # noqa: BLE001
        return False, f"抛的不是 BackendError：{exc!r}"
    return False, "没有报错（本该报错）"


def sim():
    return backend.get_backend()


async def main() -> int:
    config.BACKEND = "sim"
    backend.reset_sim()
    config.SETTLE_SEC = 0.0
    config.GRIPPER_SETTLE_SEC = 0.0
    motion._LAST = {"left": tuple(config.HOME_LEFT),
                    "right": tuple(config.HOME_RIGHT)}

    # ── 1. 九格全放一遍（左右手都用上）──────────────────────
    ok_all = True
    detail = ""
    for row in range(3):
        for col in range(3):
            good = await motion.play_turn(row, col)
            if not good:
                ok_all = False
                detail = f"({row},{col}) 放子失败"
                break
        if not ok_all:
            break
    mark("九格逐个放子（左右臂都过一遍几何检查）", ok_all, detail)

    # ── 2. 压进棋盘要报错 ──────────────────────────────────
    ok, msg = await expect_error(
        sim().call("move_pose_linear",
                   {"arm": "right",
                    "pose": {"x": 0.45, "y": 0.00, "z": config.BOARD_TOP_Z - 0.010}}),
        "压进棋盘")
    mark("夹爪压进棋盘 → 报错", ok, msg)

    # ── 3. 撞桌面要报错 ────────────────────────────────────
    ok, msg = await expect_error(
        sim().call("move_pose_linear",
                   {"arm": "right", "pose": {"x": 0.30, "y": 0.02, "z": 0.002}}),
        "撞到桌面")
    mark("手臂降到桌面 → 报错", ok, msg)

    # ── 4. 够不着要报错 ────────────────────────────────────
    ok, msg = await expect_error(
        sim().call("move_pose_linear",
                   {"arm": "right", "pose": {"x": 0.90, "y": 0.50, "z": 0.30}}),
        "够不着")
    mark("伸到够不着的地方 → 报错", ok, msg)

    # ── 5. 往已经有棋子的格子放 → 被拦下 ───────────────────
    rejected = (await motion.play_turn(0, 0)) is False
    mark("往已经有棋子的格子放 → 动作被拒绝", rejected,
         "" if rejected else "居然放成功了")

    # ── 6. 松爪太高要报错（先清盘，免得路径被已有棋子挡住）──
    backend.reset_sim()
    motion._LAST = {"left": tuple(config.HOME_LEFT),
                    "right": tuple(config.HOME_RIGHT)}
    await sim().call("gripper_open", {"arm": "right"})
    await sim().call("move_pose_linear",
                     {"arm": "right", "pose": dict(zip("xyz", config.PIECE_PICKUP))})
    await sim().call("gripper_close", {"arm": "right"})
    await sim().call("move_pose_linear",
                     {"arm": "right",
                      "pose": {"x": 0.40, "y": -0.10, "z": config.BOARD_PIECE_Z + 0.10}})
    ok, msg = await expect_error(sim().call("gripper_open", {"arm": "right"}),
                                 "弹走")
    mark("在很高的地方松爪 → 报错", ok, msg)

    # ── 7. 手臂挡住相机 → 视觉会漏，靠落子自检兜底 ───────────
    backend.reset_sim()
    motion._LAST = {"left": tuple(config.HOME_LEFT),
                    "right": tuple(config.HOME_RIGHT)}
    await sim().call("admin_place", {"owner": game_logic.RED, "row": 0, "col": 0})
    truth, _ = await sim().call("get_board_state", {})
    truth_board = game_logic.empty_board()
    for item in truth.get("points", []):
        cell = vision.cell_of_point(item["pixel"],
                                    vision.cell_rects(config.SIM_IMAGE_SIZE))
        if cell:
            truth_board[cell[0]][cell[1]] = item["owner"]

    await sim().call("move_pose_linear",
                     {"arm": "right",
                      "pose": {"x": 0.40, "y": -0.10, "z": config.BOARD_PIECE_Z + 0.02}})
    read = await vision.read_board()
    missed = (read.ok is False) or (read.board != truth_board)
    mark("手臂挡住相机 → 视觉漏检（必须靠落子自检兜住）", missed,
         f"真值 {game_logic.count(truth_board, game_logic.RED)} 红，"
         f"读到 {game_logic.count(read.board, game_logic.RED)} 红"
         + (f"；{read.reason}" if read.reason else ""))

    # ── 8. 手臂回位后读数恢复正常 ──────────────────────────
    await motion.go_home()
    read = await vision.read_board()
    mark("手臂回安全位 → 读数正常", bool(read.ok), read.reason)

    # ── 9. 映射反了要被抓出来 ──────────────────────────────
    config.PIXEL_ROW0_AT_BOTTOM = not config.PIXEL_ROW0_AT_BOTTOM
    flipped = await vision.read_board()
    config.PIXEL_ROW0_AT_BOTTOM = not config.PIXEL_ROW0_AT_BOTTOM
    unchanged = bool(flipped.ok) and flipped.board == read.board
    mark("把像素映射上下颠倒 → 读数对不上", not unchanged,
         "翻转后仍读到同一盘棋（说明棋局没被校验住）" if unchanged
         else (flipped.reason or "棋盘变了，被抓出来了"))

    # ── 10. 一局完整对局（对手随机）能走完 ──────────────────
    backend.reset_sim()
    motion._LAST = {"left": tuple(config.HOME_LEFT),
                    "right": tuple(config.HOME_RIGHT)}
    board = game_logic.empty_board()
    for _ in range(9):
        if game_logic.game_over(board):
            break
        move = game_logic.best_move(board, game_logic.RED)
        if move is None or not await motion.play_turn(*move):
            break
        board = game_logic.apply_move(board, move[0], move[1], game_logic.RED)
        if game_logic.game_over(board):
            break
        reply = game_logic.best_move(board, game_logic.BLUE)
        if reply is None:
            break
        await sim().call("admin_place", {"owner": game_logic.BLUE,
                                         "row": reply[0], "col": reply[1]})
        board = game_logic.apply_move(board, reply[0], reply[1], game_logic.BLUE)
    result = game_logic.winner(board)
    mark("一整局在虚拟硬件上走完（红 vs 最优蓝，应平局）",
         result == game_logic.DRAW, f"结果 {result}")

    # ── 11. pb_capabilities 和《使用说明》一致 ──────────────
    caps = await vision.probe()
    limits = caps.get("limits") or {}
    ok_caps = (caps.get("ok") is True
               and limits.get("targets_per_call") == 1
               and limits.get("max_concurrent") == 1
               and set(caps.get("not_offered") or {}) >= {"multi_object"})
    mark("pb_capabilities 与文档一致（单目标/单并发/无多目标）", ok_caps,
         f"targets_per_call={limits.get('targets_per_call')} "
         f"max_concurrent={limits.get('max_concurrent')}")

    # ── 12. 用 image_path 调定位 → 必须被拒（远程写不进服务端 /tmp）──
    data, _ = await sim().call("pb_locate",
                               {"image_path": "/tmp/frame.jpg",
                                "target": "the red cylinder"})
    mark("image_path 调定位被拒（远程只能用 image_base64）",
         data.get("ok") is False and "image_base64" in str(data.get("reason", "")),
         str(data.get("reason", ""))[:80])

    # ── 13. 空盘上找一个不存在的目标 → ok:false + not present，不抛异常 ──
    backend.reset_sim()
    motion._LAST = {"left": tuple(config.HOME_LEFT),
                    "right": tuple(config.HOME_RIGHT)}
    frame = await vision.capture_image()
    blank, _ = await vision.locate_raw(frame, "the red cylinder")
    mark("目标不在画面里 → ok:false 且说明 not present",
         blank.get("ok") is False and "not present" in str(blank.get("reason", "")),
         str(blank.get("reason", ""))[:80])

    # ── 14. 服务忙（每组 1 并发）→ 按 retry_after_s 重试，请求不丢 ──
    await sim().call("admin_place", {"owner": game_logic.RED, "row": 1, "col": 1})
    frame = await vision.capture_image()
    sim().pb_force_busy = 1
    points = await vision.locate(frame, "the red cylinder")
    mark("服务忙 → 自动重试后拿到点（不丢请求、不算错）", bool(points),
         f"重试后得到 {len(points)} 个点")

    # ── 15. 一色多子时 single 模式必漏（所以默认是 roi）──────────
    backend.reset_sim()
    motion._LAST = {"left": tuple(config.HOME_LEFT),
                    "right": tuple(config.HOME_RIGHT)}
    for cell in ((0, 0), (1, 1), (2, 2)):
        await sim().call("admin_place", {"owner": game_logic.RED,
                                         "row": cell[0], "col": cell[1]})
    config.VISION_MODE = "single"
    try:
        single_read = await vision.read_board()
    finally:
        config.VISION_MODE = "roi"
    red_seen = game_logic.count(single_read.board, game_logic.RED)
    roi_read = await vision.read_board()
    red_roi = game_logic.count(roi_read.board, game_logic.RED)
    mark("single 模式一色三子只看到一枚 / roi 模式全看到",
         red_seen < 3 and red_roi == 3,
         f"single 看到 {red_seen} 枚，roi 看到 {red_roi} 枚")

    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} 通过")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
