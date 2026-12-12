"""井字棋游戏逻辑：棋盘、胜负判定、AI 决策。"""

from __future__ import annotations

import copy
import math
from typing import List, Optional, Tuple

# 棋盘是一个 3×3 的二维列表：
#   0 = 空格
#   1 = 己方（红棋）
#   2 = 对方（蓝棋）
Board = List[List[int]]

# 所有可能的三连组合（行 + 列 + 两条对角线）
WIN_LINES = (
    # 行
    [(0, 0), (0, 1), (0, 2)],
    [(1, 0), (1, 1), (1, 2)],
    [(2, 0), (2, 1), (2, 2)],
    # 列
    [(0, 0), (1, 0), (2, 0)],
    [(0, 1), (1, 1), (2, 1)],
    [(0, 2), (1, 2), (2, 2)],
    # 对角线
    [(0, 0), (1, 1), (2, 2)],
    [(0, 2), (1, 1), (2, 0)],
)


def empty_board() -> Board:
    """返回空棋盘。"""
    return [[0, 0, 0], [0, 0, 0], [0, 0, 0]]


def winner(board: Board) -> int:
    """检查是否有人获胜。
    返回 1（己方胜）、2（对方胜）、0（未结束）、-1（平局）。
    """
    for line in WIN_LINES:
        a, b, c = [board[r][c] for r, c in line]
        if a != 0 and a == b == c:
            return a
    if all(cell != 0 for row in board for cell in row):
        return -1  # 平局
    return 0  # 尚未结束


def game_over(board: Board) -> bool:
    return winner(board) != 0


def available_cells(board: Board) -> List[Tuple[int, int]]:
    return [(r, c) for r in range(3) for c in range(3) if board[r][c] == 0]


def apply_move(board: Board, row: int, col: int, player: int) -> Board:
    """在副本上执行一步，返回新棋盘（不修改原棋盘）。"""
    if board[row][col] != 0:
        raise ValueError(f"格子 ({row},{col}) 已经有棋子")
    new = copy.deepcopy(board)
    new[row][col] = player
    return new


# ---------------------------------------------------------------------------
# AI 决策：Minimax
# ---------------------------------------------------------------------------

def minimax(board: Board, player: int, is_maximizing: bool) -> int:
    """返回当前局面对 player 的评分（己方胜 = +10，对方胜 = -10，平 = 0）。"""
    w = winner(board)
    if w != 0:
        if w == player:
            return 10
        if w == -1:  # 平局
            return 0
        return -10  # 对手赢

    best = -math.inf if is_maximizing else math.inf
    opp = 3 - player  # 1↔2
    for r, c in available_cells(board):
        next_player = player if is_maximizing else opp
        new_board = apply_move(board, r, c, next_player)
        score = minimax(new_board, player, not is_maximizing)
        best = max(best, score) if is_maximizing else min(best, score)
    return best


def best_move(board: Board, player: int) -> Optional[Tuple[int, int]]:
    """Minimax 选择最优落子位置。返回 (row, col) 或 None。"""
    best_score = -math.inf
    best_cell: Optional[Tuple[int, int]] = None
    for r, c in available_cells(board):
        new = apply_move(board, r, c, player)
        score = minimax(new, player, False)
        if score > best_score:
            best_score = score
            best_cell = (r, c)
    return best_cell