"""头部显示屏：全屏展示棋盘、回合、消息。

第一版的问题：
- 写好了但 main.py 一次没调用，屏幕根本没接进主循环；
- tkinter 必须在主线程跑，而主循环是 asyncio，直接调用会踩线程问题；
- 用 🔴/🔵 这种 emoji，Linux 上的 tkinter 常常渲染成方块。

现在：主线程跑 tkinter mainloop，工作线程只能 post()，靠一个队列和 root.after
在 UI 线程里落图；棋盘用 ● ○ 这类 DejaVu 里就有的字符，不吃字体运气。
"""

from __future__ import annotations

import logging
import queue
import sys
from typing import List, Optional, Sequence, Tuple

try:                                    # headless 环境（CI、无图形库的服务器）里 import 不该炸
    import tkinter as tk
    from tkinter import font as tkfont
except Exception:                       # noqa: BLE001
    tk = None                           # type: ignore[assignment]
    tkfont = None                       # type: ignore[assignment]

log = logging.getLogger(__name__)

# 0 = 空，1 = 红（先手），2 = 蓝
SYMBOLS = {0: "·", 1: "●", 2: "○"}
COLORS = {0: "#3a3a55", 1: "#ff4d5a", 2: "#4da3ff"}

BG = "#161625"
GRID_BG = "#1f2033"
TEXT = "#f2f2f7"
ACCENT = "#ffcc66"


class HeadDisplay:
    """跨线程安全的状态屏：外部只调 post_*，不直接碰控件。"""

    def __init__(self, screen: int = 2, fullscreen: bool = True) -> None:
        if tk is None or tkfont is None:
            raise RuntimeError(
                "没有 tkinter，开不了头部屏幕。装 python3-tk，或者用 --no-display 跑。")
        self._queue: "queue.Queue[Tuple[str, object]]" = queue.Queue()
        self.root = tk.Tk()
        self.root.title("井字棋")
        self.root.configure(bg=BG)

        self._place_window(screen, fullscreen)

        self.title_font = tkfont.Font(family="DejaVu Sans", size=44, weight="bold")
        self.cell_font = tkfont.Font(family="DejaVu Sans", size=96)
        self.msg_font = tkfont.Font(family="DejaVu Sans", size=34)

        tk.Label(self.root, text="井 字 棋", font=self.title_font,
                 fg=ACCENT, bg=BG).pack(pady=(24, 8))

        self.grid_frame = tk.Frame(self.root, bg=GRID_BG)
        self.grid_frame.pack(pady=12)
        self.cells: List[List[tk.Label]] = []
        for r in range(3):
            row = []
            for c in range(3):
                label = tk.Label(self.grid_frame, text="·", font=self.cell_font,
                                 width=2, height=1, relief="solid", borderwidth=3,
                                 fg=COLORS[0], bg=GRID_BG)
                label.grid(row=r, column=c, padx=6, pady=6, sticky="nsew")
                row.append(label)
            self.cells.append(row)

        self.msg_label = tk.Label(self.root, text="准备中…", font=self.msg_font,
                                  fg=TEXT, bg=BG)
        self.msg_label.pack(pady=18)

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._closed = False
        self.root.update()

    # ── 窗口摆放 ───────────────────────────────────────────
    def _place_window(self, screen: int, fullscreen: bool) -> None:
        rect = _monitor_rect(screen)
        if rect is not None:
            x, y, w, h = rect
            self.root.geometry(f"{w}x{h}+{x}+{y}")
        if fullscreen:
            try:
                self.root.attributes("-fullscreen", True)
            except tk.TclError:
                pass

    def _on_close(self) -> None:
        self._closed = True
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    # ── 给工作线程用的接口（线程安全） ─────────────────────
    def post_board(self, board: List[List[int]]) -> None:
        self._queue.put(("board", [row[:] for row in board]))

    def post_message(self, text: str) -> None:
        self._queue.put(("message", str(text)))

    def post_turn(self, player: int) -> None:
        self._queue.put(("message", f"轮到 {'● 红方' if player == 1 else '○ 蓝方'}"))

    def post_result(self, board: List[List[int]]) -> None:
        self._queue.put(("result", [row[:] for row in board]))

    def post_close(self) -> None:
        self._queue.put(("close", None))

    # ── UI 线程内部 ────────────────────────────────────────
    def _pump(self) -> None:
        if self._closed:
            return
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "board":
                    self._render_board(payload)          # type: ignore[arg-type]
                elif kind == "message":
                    self.msg_label.config(text=str(payload))
                elif kind == "result":
                    self._render_result(payload)         # type: ignore[arg-type]
                elif kind == "close":
                    self._on_close()
                    return
        except queue.Empty:
            pass
        try:
            self.root.after(60, self._pump)
        except tk.TclError:
            pass

    def _render_board(self, board: List[List[int]],
                      highlight: Optional[Sequence[Tuple[int, int]]] = None) -> None:
        line = set(highlight) if highlight else set()
        for r in range(3):
            for c in range(3):
                value = board[r][c]
                bg = GRID_BG
                if (r, c) in line:
                    bg = "#3b3b1f"
                self.cells[r][c].config(text=SYMBOLS.get(value, "?"),
                                        fg=COLORS.get(value, TEXT), bg=bg)

    def _render_result(self, board: List[List[int]]) -> None:
        import game_logic
        w = game_logic.winner(board)
        self._render_board(board, game_logic.winning_line(board))
        if w == game_logic.RED:
            self.msg_label.config(text="● 红方胜", fg=COLORS[1])
        elif w == game_logic.BLUE:
            self.msg_label.config(text="○ 蓝方胜", fg=COLORS[2])
        else:
            self.msg_label.config(text="平局", fg=ACCENT)

    def mainloop(self) -> None:
        self.root.after(60, self._pump)
        try:
            self.root.mainloop()
        finally:
            self._closed = True


class NullDisplay:
    """没有屏幕时（headless / --no-display）的替身，只把状态写日志。"""

    def post_board(self, board) -> None:
        log.info("棋盘：\n%s", _fmt(board))

    def post_message(self, text: str) -> None:
        log.info("屏幕：%s", text)

    def post_turn(self, player: int) -> None:
        log.info("屏幕：轮到 %s", "红" if player == 1 else "蓝")

    def post_result(self, board) -> None:
        log.info("屏幕：结局 %s", _fmt(board))

    def post_close(self) -> None:
        pass

    def mainloop(self) -> None:
        pass


def _fmt(board) -> str:
    symbol = {0: ".", 1: "X", 2: "O"}
    return "\n".join(" ".join(symbol[board[r][c]] for c in range(3)) for r in range(3))


# ---------------------------------------------------------------------------
# 找第二块屏
# ---------------------------------------------------------------------------

def _monitor_rect(index: int = 2) -> Optional[Tuple[int, int, int, int]]:
    """返回第 index 块屏的 (x, y, w, h)，找不到返回 None。"""
    try:
        if sys.platform.startswith("win"):
            return _windows_monitor_rect(index)
        return _xrandr_monitor_rect(index)
    except Exception as exc:
        log.debug("找外接屏失败：%s", exc)
        return None


def _windows_monitor_rect(index: int) -> Optional[Tuple[int, int, int, int]]:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    rects: List[Tuple[int, int, int, int]] = []
    proc_type = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HANDLE, wintypes.HDC,
                                   ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def callback(hmon, hdc, lprect, lparam):
        r = lprect.contents
        rects.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
        return 1

    user32.EnumDisplayMonitors(0, 0, proc_type(callback), 0)
    if len(rects) < index:
        return None
    x, y, w, h = rects[index - 1]
    return x, y, w, h


def _xrandr_monitor_rect(index: int) -> Optional[Tuple[int, int, int, int]]:
    import re
    import subprocess

    out = subprocess.run(["xrandr", "--listmonitors"], capture_output=True,
                         text=True, timeout=5)
    found: List[Tuple[int, int, int, int]] = []
    for line in out.stdout.splitlines():
        # " 0: +*HDMI-1 1920/527x1080/296+0+0  HDMI-1"
        match = re.search(r"(\d+)/\d+x(\d+)/\d+([+-]\d+)([+-]\d+)", line)
        if match:
            w, h, x, y = (int(match.group(i)) for i in range(1, 5))
            found.append((x, y, w, h))
    if len(found) < index:
        return None
    return found[index - 1]


# ── 独立预览：不接机器人也能看屏幕长什么样 ─────────────────
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    disp = HeadDisplay(screen=2, fullscreen=False)
    board = [[0, 0, 0], [0, 0, 0], [0, 0, 0]]
    disp.post_board(board)
    disp.post_turn(1)

    def step2():
        board[1][1] = 1
        disp.post_board(board)
        disp.post_turn(2)

    def step3():
        board[0][0] = 2
        disp.post_board(board)
        disp.post_message("比赛进行中…")

    def step4():
        board[2][2] = 1
        disp.post_result(board)

    disp.root.after(600, step2)
    disp.root.after(1400, step3)
    disp.root.after(2200, step4)
    disp.root.after(4000, disp.post_close)
    disp.mainloop()
