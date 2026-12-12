"""井字棋逻辑：棋盘、胜负判定、合法性校验、Minimax AI。

相对第一版的改动：
- winner() 保留原语义（1/2/0/-1），另加 winning_line() 供屏幕高亮；
- 新增 is_legal()：棋子数、先行方、双赢这类自检。视觉结果可疑时能立刻报出来，
  这是“没有调试机会”时唯一的防线；
- Minimax 加深度惩罚（能赢就尽快赢，不磨到最后一步）和 alpha-beta 剪枝；
- best_move() 在同分最优里可随机挑一个，避免每局走成一模一样。
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

# 棋盘是 3×3 二维列表：0 = 空格，1 = 红（先手），2 = 蓝
Board = List[List[int]]

RED = 1
BLUE = 2
DRAW = -1
ONGOING = 0


@dataclass
class ReadResult:
    """一次视觉读数。ok=False 表示这次看到的棋盘不可信，调用方必须停下来复核。

    放在这里而不是 vision.py，是为了干跑（--dry-run）时不依赖 mcp/Pillow 也能用。
    """
    board: Board = field(default_factory=lambda: [[0, 0, 0], [0, 0, 0], [0, 0, 0]])
    ok: bool = False
    reason: str = ""
    image: str = ""

    def __bool__(self) -> bool:
        return self.ok

WIN_LINES: Tuple[Tuple[Tuple[int, int], ...], ...] = (
    # 行
    ((0, 0), (0, 1), (0, 2)),
    ((1, 0), (1, 1), (1, 2)),
    ((2, 0), (2, 1), (2, 2)),
    # 列
    ((0, 0), (1, 0), (2, 0)),
    ((0, 1), (1, 1), (2, 1)),
    ((0, 2), (1, 2), (2, 2)),
    # 对角线
    ((0, 0), (1, 1), (2, 2)),
    ((0, 2), (1, 1), (2, 0)),
)

# 落子优先顺序：中心 → 四角 → 四边。只影响“同分时先试哪个”，不影响胜负。
_ORDER: Tuple[Tuple[int, int], ...] = (
    (1, 1),
    (0, 0), (0, 2), (2, 0), (2, 2),
    (0, 1), (1, 0), (1, 2), (2, 1),
)


# ---------------------------------------------------------------------------
# 基础操作
# ---------------------------------------------------------------------------

def empty_board() -> Board:
    return [[0, 0, 0], [0, 0, 0], [0, 0, 0]]


def clone(board: Board) -> Board:
    return [row[:] for row in board]


def in_range(row: int, col: int) -> bool:
    return 0 <= row <= 2 and 0 <= col <= 2


def count(board: Board, player: int) -> int:
    return sum(1 for row in board for cell in row if cell == player)


def winner(board: Board) -> int:
    """返回 RED / BLUE / DRAW(-1) / ONGOING(0)。"""
    for line in WIN_LINES:
        a = board[line[0][0]][line[0][1]]
        if a == 0:
            continue
        if all(board[r][c] == a for r, c in line):
            return a
    if all(cell != 0 for row in board for cell in row):
        return DRAW
    return ONGOING


def winning_line(board: Board) -> Optional[Sequence[Tuple[int, int]]]:
    """有人赢了就返回那三格，否则 None。"""
    w = winner(board)
    if w in (RED, BLUE):
        for line in WIN_LINES:
            if all(board[r][c] == w for r, c in line):
                return line
    return None


def game_over(board: Board) -> bool:
    return winner(board) != ONGOING


def available_cells(board: Board) -> List[Tuple[int, int]]:
    return [(r, c) for r in range(3) for c in range(3) if board[r][c] == 0]


def _ordered_cells(board: Board) -> List[Tuple[int, int]]:
    return [(r, c) for r, c in _ORDER if board[r][c] == 0]


def apply_move(board: Board, row: int, col: int, player: int) -> Board:
    """在副本上落一子，返回新棋盘（不改原棋盘）。"""
    if not in_range(row, col):
        raise ValueError(f"坐标越界 ({row},{col})")
    if board[row][col] != 0:
        raise ValueError(f"格子 ({row},{col}) 已经有棋子")
    new = clone(board)
    new[row][col] = player
    return new


# ---------------------------------------------------------------------------
# 合法性自检：视觉读数不对时第一时间停下，而不是对着错棋盘下棋
# ---------------------------------------------------------------------------

def is_legal(board: Board) -> Tuple[bool, str]:
    if len(board) != 3 or any(len(row) != 3 for row in board):
        return False, "棋盘尺寸不是 3×3"
    for row in board:
        for cell in row:
            if cell not in (0, 1, 2):
                return False, f"出现非法棋子值 {cell!r}"

    red = count(board, RED)
    blue = count(board, BLUE)
    if red - blue not in (0, 1):
        return False, f"红 {red} 蓝 {blue}，数量对不上（红先手，差值只能是 0 或 1）"

    red_win = winner_line_player(board, RED)
    blue_win = winner_line_player(board, BLUE)
    if red_win and blue_win:
        return False, "红蓝同时三连，不可能出现"
    # 红先手：红下完是 red == blue + 1，蓝下完是红蓝相等。
    # 若蓝已赢而红比蓝多一子，说明红赢之后还下了一手，非法。
    if blue_win and red == blue + 1:
        return False, "蓝已三连但红多一子，棋局状态错乱"
    if red_win and red == blue:
        return False, "红已三连但双方同数，棋局状态错乱"
    return True, ""


def winner_line_player(board: Board, player: int) -> bool:
    return any(all(board[r][c] == player for r, c in line) for line in WIN_LINES)


# ---------------------------------------------------------------------------
# AI：Minimax + alpha-beta
# ---------------------------------------------------------------------------

_WIN_SCORE = 10


def _search(board: Board, me: int, turn: int, depth: int,
            alpha: float, beta: float) -> float:
    w = winner(board)
    if w == me:
        return _WIN_SCORE - depth      # 越早赢分越高
    if w == DRAW:
        return 0
    if w == 3 - me:
        return depth - _WIN_SCORE      # 越晚输越好

    cells = _ordered_cells(board)
    if turn == me:
        best = -float("inf")
        for r, c in cells:
            best = max(best, _search(apply_move(board, r, c, me), me, 3 - me,
                                     depth + 1, alpha, beta))
            alpha = max(alpha, best)
            if beta <= alpha:
                break
        return best
    best = float("inf")
    for r, c in cells:
        best = min(best, _search(apply_move(board, r, c, 3 - me), me, me,
                                 depth + 1, alpha, beta))
        beta = min(beta, best)
        if beta <= alpha:
            break
    return best


def best_move(board: Board, player: int,
              rng: Optional[random.Random] = None) -> Optional[Tuple[int, int]]:
    """返回最优落子；同分最优有多个时，给了 rng 就随机挑一个。"""
    cells = _ordered_cells(board)
    if not cells:
        return None

    scored = []
    for r, c in cells:
        score = _search(apply_move(board, r, c, player), player, 3 - player,
                        1, -float("inf"), float("inf"))
        scored.append((score, (r, c)))

    top = max(s for s, _ in scored)
    best = [move for s, move in scored if s == top]
    if rng is not None and len(best) > 1:
        return rng.choice(best)
    return best[0]


def random_move(board: Board, player: int,
                rng: Optional[random.Random] = None) -> Optional[Tuple[int, int]]:
    cells = available_cells(board)
    if not cells:
        return None
    r = rng or random
    return r.choice(cells)


def format_board(board: Board) -> str:
    symbol = {0: ".", 1: "X", 2: "O"}
    return "\n".join(" ".join(symbol[board[r][c]] for c in range(3)) for r in range(3))
