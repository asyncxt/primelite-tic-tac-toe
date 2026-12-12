#!/usr/bin/env python3
"""井字棋主循环：视觉识别 → 策略决策 → 运动执行 → 等待对方。"""

import asyncio
import time

import game_logic
import motion
import vision


PLAYER = 1  # 己方：红棋
OPPONENT = 2  # 对方：蓝棋


async def wait_for_my_turn(old_board, max_wait: float = 120.0):
    """等待对方落子完成。
    策略：反复拍照 + 识别棋盘，直到棋盘变化 & 手臂离开棋盘区域。
    """
    deadline = time.time() + max_wait
    while time.time() < deadline:
        path = await vision.capture_image()
        new_board = await vision.read_board(path)
        if new_board != old_board:
            print(f"[等待] 棋盘变化：{old_board} → {new_board}")
            return new_board
        await asyncio.sleep(2.0)
    raise TimeoutError("等待对方落子超时")


async def my_turn(board):
    """执行自己的回合：决策 → 运动。"""
    move = game_logic.best_move(board, PLAYER)
    if move is None:
        print("[我] 棋盘已满，无法落子")
        return board

    r, c = move
    print(f"[我] 决定落子 ({r}, {c})")

    ok = await motion.arm()
    if not ok:
        print("[我] arm 失败")
        return board

    ok = await motion.play_turn(r, c)
    if not ok:
        print(f"[我] 落子 ({r}, {c}) 失败，尝试收回")
        await motion.go_home()
        return board

    new_board = game_logic.apply_move(board, r, c, PLAYER)
    print(f"[我] 落子完成，当前棋盘:\n{_fmt_board(new_board)}")
    return new_board


async def main():
    print("=== 井字棋开始 ===")
    board = game_logic.empty_board()

    await motion.go_home()

    while not game_logic.game_over(board):
        board = await my_turn(board)
        w = game_logic.winner(board)
        if w != 0:
            break

        board = await wait_for_my_turn(board)

    w = game_logic.winner(board)
    if w == PLAYER:
        print("我赢了！")
    elif w == OPPONENT:
        print("对方赢了。")
    else:
        print("平局。")

    await motion.go_home()
    await motion.stop()


def _fmt_board(board):
    rows = []
    symbol = {0: ".", 1: "X", 2: "O"}
    for r in range(3):
        rows.append(" ".join(symbol[board[r][c]] for c in range(3)))
    return "\n".join(rows)


if __name__ == "__main__":
    asyncio.run(main())