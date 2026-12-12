"""头部显示屏：全屏展示棋盘状态、回合、消息。

通过 HDMI 外接作为第二屏幕。Linux 下自动检测并全屏打开。
如果没有第二屏，回退到本机窗口模式。
"""

from __future__ import annotations

import subprocess
import sys
import tkinter as tk
from tkinter import font as tkfont


# ── 棋盘符号 ─────────────────────────────────────────────
SYMBOLS = {0: "·", 1: "🔴", 2: "🔵"}   # 空 / 红 / 蓝


class HeadDisplay:
    """井字棋状态显示屏。"""

    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Tic-Tac-Toe")
        self.root.configure(bg="#1a1a2e")

        # ── 尝试推到第二屏 ──
        self._move_to_external()

        # ── 字体 ──
        self.title_font = tkfont.Font(family="DejaVu Sans", size=48, weight="bold")
        self.cell_font  = tkfont.Font(family="DejaVu Sans", size=72)
        self.msg_font   = tkfont.Font(family="DejaVu Sans", size=36)

        # ── 标题行 ──
        self.title_label = tk.Label(
            self.root, text="井字棋", font=self.title_font,
            fg="#e94560", bg="#1a1a2e")
        self.title_label.pack(pady=(30, 10))

        # ── 棋盘 3×3 网格 ──
        self.grid_frame = tk.Frame(self.root, bg="#16213e")
        self.grid_frame.pack(pady=20)
        self.cells: list[list[tk.Label]] = []
        for r in range(3):
            row = []
            for c in range(3):
                lbl = tk.Label(
                    self.grid_frame, text="·", font=self.cell_font,
                    width=2, height=1, relief="solid", borderwidth=2,
                    fg="#0f3460", bg="#16213e")
                lbl.grid(row=r, column=c, padx=4, pady=4, sticky="nsew")
                row.append(lbl)
            self.cells.append(row)

        # ── 状态消息 ──
        self.msg_label = tk.Label(
            self.root, text="等待开始...", font=self.msg_font,
            fg="#f5f5f5", bg="#1a1a2e")
        self.msg_label.pack(pady=20)

        # ── 首次刷新 ──
        self.root.update()

    def _move_to_external(self):
        """尝试把窗口推到外接显示屏（HDMI）。"""
        try:
            out = subprocess.run(
                ["xrandr", "--listmonitors"],
                capture_output=True, text=True, timeout=5)
            lines = out.stdout.strip().split("\n")
            # 找第二个显示器
            for line in lines:
                if line.startswith(" ") and "+" in line and "Monitors" not in line:
                    # e.g. " 1: +HDMI-1 1920/527x1080/296+0+0  HDMI-1"
                    geom = line.split()[2] if len(line.split()) >= 3 else ""
                    if "+" in geom:
                        self.root.geometry(f"800x600{geom[geom.find('+'):]}")
                        self.root.attributes("-fullscreen", True)
                        return
        except Exception:
            pass

    def update_board(self, board: list[list[int]]):
        """刷新棋盘显示。board: 3×3, 0=空 1=红 2=蓝。"""
        for r in range(3):
            for c in range(3):
                v = board[r][c]
                text = SYMBOLS.get(v, "?")
                fg = "#e94560" if v == 1 else "#0f3460" if v == 2 else "#555"
                self.cells[r][c].config(text=text, fg=fg)
        self.root.update()

    def message(self, text: str):
        """显示底部消息。"""
        self.msg_label.config(text=text)
        self.root.update()

    def show_turn(self, player: int):
        """显示当前回合。"""
        name = "🔴 红方" if player == 1 else "🔵 蓝方"
        self.message(f"轮到 {name}")

    def show_result(self, board: list[list[int]]):
        """显示终局结果。"""
        from game_logic import winner as _winner
        w = _winner(board)
        if w == 1:
            self.message("🔴 红方胜！")
        elif w == 2:
            self.message("🔵 蓝方胜！")
        else:
            self.message("平局！")
        self.root.update()

    def close(self):
        self.root.destroy()


# ── 全局单例 ──
_display: HeadDisplay | None = None


def get() -> HeadDisplay:
    global _display
    if _display is None:
        _display = HeadDisplay()
    return _display


# ── 独立测试 ──
if __name__ == "__main__":
    import time
    d = HeadDisplay()
    board = [[0, 0, 0], [0, 0, 0], [0, 0, 0]]
    d.update_board(board)
    d.show_turn(1)
    time.sleep(2)

    # 模拟红棋走中间
    board[1][1] = 1
    d.update_board(board)
    d.show_turn(2)
    time.sleep(2)

    # 蓝棋走左上
    board[0][0] = 2
    d.update_board(board)
    d.message("比赛进行中...")
    time.sleep(2)

    d.close()