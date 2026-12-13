"""机器人头部屏幕：左边棋盘，右边真实函数调用日志。

跟 display.HeadDisplay 的区别
-----------------------------
HeadDisplay 是给对局者看的，只有状态。这一块是给**开发/评审**看的：
左边是对面看到的棋盘（红圈机器人 / 绿圈人），右边是同一时刻后端实际收到的每一条调用。

日志不是事后总结，是调用发生的同一瞬间打上来的——`StubBackend` 每进一个方法先记一行，
所以屏幕上看到什么，就是代码真的调了什么。

投到哪块屏
----------
默认 screen=2（第三块屏），也就是机器人头部接的那块。找不到就退回主屏并提示，
不要静默失败——找不到屏这件事得让人知道。
"""

from __future__ import annotations

import queue
import time
from typing import List, Optional, Sequence, Tuple

try:
    import tkinter as tk
except Exception:                                     # headless
    tk = None                                         # type: ignore[assignment]

import game_logic

BG = "#0e0e16"
PANEL = "#161626"
LINE = "#3a3a55"
TEXT = "#e8e8f0"
DIM = "#7a7a95"
RED = "#ff4d5a"
GREEN = "#3ddc84"
ACCENT = "#ffcc66"


class RobotScreen:
    """棋盘 + 日志，两块并排。"""

    def __init__(self, screen: int = 2, fullscreen: bool = False):
        if tk is None:
            raise RuntimeError("没有 tkinter，开不了屏幕")
        self.root = tk.Tk()
        self.root.title("PrimeLite · 井字棋")
        self.root.configure(bg=BG)
        self._q: "queue.Queue[tuple]" = queue.Queue()
        self._closed = False
        self._board: List[List[int]] = game_logic.empty_board()
        self._msg = ""
        self._place_window(screen, fullscreen)
        self._build()
        # 那块屏上原来可能压着别的东西（比如机器人自带的待机脸），
        # 不置顶就永远看不见我们这块。
        try:
            self.root.attributes("-topmost", True)
        except Exception:
            pass

    # ---- 布局 ----

    def _place_window(self, screen: int, fullscreen: bool) -> None:
        geo = None
        try:
            import display as display_mod
            geo = display_mod._monitor_rect(screen)
        except Exception:
            geo = None
        if geo is None:
            print(f"没找到第 {screen} 块屏，先开在主屏上；要投到机器人那块就用 --screen 指定")
            if fullscreen:
                self.root.attributes("-fullscreen", True)
            return
        x, y, w, h = geo
        self._panel_w = max(240, int(w * 0.44))
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        if fullscreen:
            try:
                self.root.attributes("-fullscreen", True)
            except Exception:
                pass

    def _build(self) -> None:
        outer = tk.Frame(self.root, bg=BG)
        outer.pack(fill="both", expand=True, padx=12, pady=12)

        left = tk.Frame(outer, bg=BG)
        left.pack(side="left", fill="both", expand=True)
        self.canvas = tk.Canvas(left, bg=PANEL, highlightthickness=2,
                                highlightbackground=LINE)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _e: self._draw())

        right = tk.Frame(outer, bg=BG, width=getattr(self, "_panel_w", 300))
        right.pack(side="right", fill="y", padx=(12, 0))
        right.pack_propagate(False)

        head = tk.Frame(right, bg=BG)
        head.pack(fill="x")
        tk.Label(head, text="真实函数调用", bg=BG, fg=ACCENT,
                 font=("Microsoft YaHei", 14, "bold"), anchor="w").pack(side="left")
        for text, color in (("机器人", RED), ("人", GREEN)):
            tk.Label(head, text="●", bg=BG, fg=color,
                     font=("Microsoft YaHei", 13)).pack(side="right", padx=(2, 0))
            tk.Label(head, text=text, bg=BG, fg=DIM,
                     font=("Microsoft YaHei", 11)).pack(side="right")

        self.log = tk.Text(right, bg=PANEL, fg=TEXT, insertbackground=TEXT,
                           font=("Consolas", 10), bd=0, padx=8, pady=6,
                           wrap="char", height=24)
        self.log.pack(fill="both", expand=True, pady=(6, 0))
        self.log.configure(state="disabled")
        self.status = tk.Label(right, text="", bg=PANEL, fg=ACCENT, anchor="w",
                               font=("Microsoft YaHei", 12), wraplength=getattr(self, "_panel_w", 300) - 20,
                               justify="left", padx=8, pady=6)
        self.status.pack(fill="x", pady=(6, 0))

    # ---- 画棋盘 ----

    def _draw(self) -> None:
        c = self.canvas
        c.delete("all")
        w, h = c.winfo_width(), c.winfo_height()
        if w < 50 or h < 50:
            return
        side = min(w * 0.94, h * 0.84)
        x0 = (w - side) / 2
        y0 = (h - side) / 2
        cell = side / 3.0
        for i in range(1, 3):                                 # 井字
            c.create_line(x0 + i * cell, y0, x0 + i * cell, y0 + side, fill=LINE, width=3)
            c.create_line(x0, y0 + i * cell, x0 + side, y0 + i * cell, fill=LINE, width=3)
        c.create_rectangle(x0, y0, x0 + side, y0 + side, outline=LINE, width=3)
        r = cell * 0.28
        for row in range(3):
            for col in range(3):
                v = self._board[row][col]
                cx = x0 + (col + 0.5) * cell
                cy = y0 + (row + 0.5) * cell
                if v == 1:
                    c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=RED, outline="")
                elif v == 2:
                    c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=GREEN, outline="")
                # 格子代号，方便对日志
                c.create_text(x0 + (col + 0.5) * cell, y0 + (row + 0.92) * cell,
                              text=f"{'ABC'[row]}{col + 1}", fill=DIM,
                              font=("Consolas", 13))
        # 底部留一条给状态话，图例在右边面板顶上，不在这里抢位置
        if self._msg:
            c.create_text(w / 2, y0 + side + 22, text=self._msg, fill=ACCENT,
                          font=("Microsoft YaHei", 14))

    # ---- 线程安全入口（外部只调这几个）----

    def post_board(self, board) -> None:
        self._q.put(("board", board))

    def post_message(self, text: str) -> None:
        self._q.put(("msg", text))

    def post_log(self, line: str) -> None:
        self._q.put(("log", line))

    def post_close(self) -> None:
        self._q.put(("close", None))

    # ---- 主线程泵 ----

    def _pump(self) -> None:
        try:
            while True:
                kind, payload = self._q.get_nowait()
                if kind == "board":
                    self._board = payload
                    self._draw()
                elif kind == "msg":
                    self._msg = payload
                    self.status.config(text=payload)
                    self._draw()
                elif kind == "log":
                    self.log.configure(state="normal")
                    self.log.insert("end", payload + "\n")
                    self.log.see("end")
                    self.log.configure(state="disabled")
                elif kind == "close":
                    self._closed = True
                    self.root.quit()
                    return
        except queue.Empty:
            pass
        if not self._closed:
            try:
                self.root.after(50, self._pump)
            except tk.TclError:
                pass

    def mainloop(self) -> None:
        self.root.after(50, self._pump)
        try:
            self.root.mainloop()
        finally:
            self._closed = True
            try:
                self.root.destroy()
            except Exception:
                pass
