"""一局井字棋的完整流程。

    开始 → 读棋盘 → 算下一手 → 真世界落子 → 等人下 → 发现人下完了 → 回上一步 → 结束 → 恢复初始状态

每一步都配一句话，说完再做，别闷头动。台词按局面挑，不是固定串词：
自己快赢、对方快赢、被堵、开局、收尾，说的话不一样。

跑法
----
    python flow.py --stub --demo-human            # 屏幕当棋盘，对手由程序代下，整局能跑完
    python flow.py --stub --board "1.2......"     # 指定开局局面，你自己在屏幕上点
    python flow.py --board "........."            # 接真机（McpBackend 还是空壳，会明确报错）

--demo-human 只在替身模式下有效：等人下棋时程序替人随机走一步，
用来把整条流水线跑通、看台词和状态机对不对。
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import random
import sys
from typing import List, Optional, Sequence, Tuple

import game_logic
import points as points_mod
import robot_api

log = logging.getLogger(__name__)

Board = List[List[int]]
HUMAN = game_logic.BLUE
ROBOT = game_logic.RED

# 格子叫法：行 A/B/C（从相机看过去的远到近），列 1/2/3（左到右）
def cell_name(row: int, col: int) -> str:
    return f"{'ABC'[row]}{col + 1}"


def parse_board(text: str) -> Board:
    """'1.2......' → 棋盘。1=机器人 2=人 .=空。也认 0 当空。"""
    cells = [ch for ch in text.strip() if ch not in " ,|\n\t"]
    if len(cells) != 9:
        raise ValueError(f"要 9 个字符，给了 {len(cells)} 个：{text!r}")
    board = game_logic.empty_board()
    for i, ch in enumerate(cells):
        if ch in ".0_":
            continue
        if ch not in "12":
            raise ValueError(f"第 {i + 1} 个字符 {ch!r} 不认识，只能用 1 / 2 / .")
        board[i // 3][i % 3] = int(ch)
    ok, why = game_logic.is_legal(board)
    if not ok:
        raise ValueError(f"这个局面不合法：{why}")
    return board


# ---------------------------------------------------------------------------
# 台词：按局面挑，不是念稿
# ---------------------------------------------------------------------------

OPENING = [
    "棋盘我看见了，九格都在。你先还是我先？",
    "开局了。我在你对面，看得见棋盘。",
    "来一局吧，我把子摆好就能开始。",
]

I_GO_FIRST = [
    "那我先来，中间那格我先占了。",
    "我先手，从中间开始最稳。",
]

MY_TURN_THREAT = [          # 我这一步能赢
    "这步该收了，{cell}。",
    "你那边漏了，{cell} 我拿下。",
]

MY_TURN_BLOCK = [           # 我必须挡
    "等等，你差一个子就成线了，我得挡在 {cell}。",
    "{cell} 不能给你，我先堵上。",
]

MY_TURN_MID = [
    "我想了一下，落 {cell}。",
    "{cell} 这格现在最划算。",
    "嗯……{cell} 吧。",
]

WAIT_HUMAN = [
    "轮到你了，慢慢来。",
    "你下吧，我等着。",
    "该你了。棋子碰一下棋盘我就知道。",
]

SAW_MOVE = [
    "看到了，你下在 {cell}。",
    "{cell}，收到。",
    "行，{cell} 是你的了。",
]

HUMAN_THREAT = [
    "你这手有点危险，我盯着呢。",
    "你差一个就赢了，别急。",
]

RESULT = {
    ROBOT: ["这局我赢了，不过你中间那步挺刁。", "我赢了。再来一局？"],
    HUMAN: ["你赢了，{cell} 那条线我没拦住。", "这局是你的，我认。"],
    game_logic.DRAW: ["平局，谁也没漏。", "和棋，这局干净。"],
}


class Flow:
    """一局棋的状态机。"""

    def __init__(self, robot: robot_api.Robot, backend: robot_api.Backend,
                 board: Optional[Board] = None, demo_human: bool = False,
                 who_first: str = "robot", quiet: bool = False, pace: float = 0.0):
        self.robot = robot
        self.b = backend
        self.board: Board = game_logic.clone(board) if board else game_logic.empty_board()
        self.demo_human = demo_human
        self.who_first = who_first
        self.quiet = quiet
        self.pace = max(0.0, float(pace))     # 两手之间至少隔这么久（秒）
        self._last_said = ""

    async def _pace(self) -> None:
        """两手之间的间隔。"""
        if self.pace > 0:
            if not self.quiet:
                print(f"  … 等 {self.pace:.0f} 秒")
            await asyncio.sleep(self.pace)

    # ---- 说话（同一句不连着说两次）----

    async def say(self, variants: Sequence[str], cell: str = "") -> None:
        pool = [v for v in variants if v != self._last_said] or list(variants)
        text = random.choice(pool).format(cell=cell) if cell else random.choice(pool)
        self._last_said = text
        if not self.quiet:
            print(f"  🤖 {text}")
        await self.b.say(text)

    # ---- 各阶段 ----

    async def begin(self) -> None:
        print("\n=== 开始 ===")
        await self.robot.start()                       # 连上 + 回初始位
        await self.b.show_board(self.board)
        await self.say(OPENING)

    async def read_state(self) -> Board:
        """读一眼当前棋盘。

        替身模式下就是屏幕上的那份；真机上这一步会走相机 + PhysBrain。
        读不出来就报错，不要拿旧棋盘硬走。
        """
        try:
            board = await self.robot.read_board()
        except NotImplementedError:
            raise
        except Exception as exc:
            log.error("读棋盘失败：%s", exc)
            raise
        if not game_logic.is_legal(board)[0]:
            raise RuntimeError(f"读出来的棋盘不合法：{game_logic.is_legal(board)[1]}")
        return board

    def choose_move(self) -> Tuple[int, int]:
        move = game_logic.best_move(self.board, ROBOT)
        if move is None:
            raise RuntimeError("算不出落子点，棋盘可能已经结束了")
        return move

    def describe_move(self, row: int, col: int) -> Sequence[str]:
        """按这步的性质挑台词：能赢 / 必须挡 / 平常一手。"""
        probe = game_logic.apply_move(self.board, row, col, ROBOT)
        if game_logic.winner(probe) == ROBOT:
            return MY_TURN_THREAT
        human = game_logic.apply_move(self.board, row, col, HUMAN)
        if game_logic.winner(human) == HUMAN:
            return MY_TURN_BLOCK
        return MY_TURN_MID

    async def wait_human(self, before: Board) -> Board:
        """等人下完。

        判据是「棋盘上多了一个人的子，且连续两次读数一样」——
        只等一个读数会在人手还没松开的时候误判。
        """
        await self.say(WAIT_HUMAN)
        want = game_logic.count(before, HUMAN) + 1

        if self.demo_human:
            await self._pace()                     # 代下的“人”也隔这么久落子
            board = self._simulate_human_move(before)
            await self.b.show_board(board)
            return board

        for _ in range(600):                       # 最长约一分钟
            board = await self.read_state()
            if game_logic.count(board, HUMAN) >= want:
                again = await self.read_state()
                if again == board:
                    return board
            await asyncio.sleep(0.1)
        raise TimeoutError("等了一分钟还没看到人落子；不猜，交给人处理")

    def _simulate_human_move(self, board: Board) -> Board:
        """替身模式专用：程序替人下一步，用来把流程跑通。"""
        cells = game_logic.available_cells(board)
        if not cells:
            return board
        row, col = random.choice(cells)
        return game_logic.apply_move(board, row, col, HUMAN)

    async def end(self, result: int, last_cell: str = "") -> None:
        print("\n=== 结束 ===")
        try:
            if result == HUMAN:
                await self.say(RESULT[HUMAN], cell=last_cell or "那条线")
            else:
                await self.say(RESULT[result])
        finally:
            await self.robot.finish()              # 松爪 + 回初始位 + 关后端
            await self.b.show_board(self.board, "本局结束")

    # ---- 主循环 ----

    async def run(self) -> int:
        await self.begin()
        empty = (game_logic.count(self.board, ROBOT) == 0
                 and game_logic.count(self.board, HUMAN) == 0)

        # 第一步：谁先手。机器人先手就占中心，人先手就先等他。
        if empty and self.who_first == "robot":
            await self.say(I_GO_FIRST)
            await self.robot.play_move(1, 1, self.board)
            self.board = game_logic.apply_move(self.board, 1, 1, ROBOT)

        if not game_logic.game_over(self.board):
            before = self.board
            self.board = await self.wait_human(before)
            added = self._what_added(before, self.board)
            if added:
                await self.say(SAW_MOVE, cell=cell_name(*added))
            if game_logic.winner(self.board) == HUMAN:
                await self.say(HUMAN_THREAT)

        while not game_logic.game_over(self.board):
            # 1. 读棋盘状态（真机上是视觉，替身是屏幕）
            if not self.demo_human:
                self.board = await self.read_state()
            if game_logic.game_over(self.board):
                break

            # 2. 算下一手 + 说一句
            row, col = self.choose_move()
            await self._pace()
            await self.say(self.describe_move(row, col), cell=cell_name(row, col))

            # 3. 在现实世界里落子
            await self.robot.play_move(row, col, self.board)
            self.board = game_logic.apply_move(self.board, row, col, ROBOT)
            if game_logic.game_over(self.board):
                break

            # 4. 等人下完，再回到第 1 步
            before = self.board
            self.board = await self.wait_human(before)
            added = self._what_added(before, self.board)
            if added:
                await self.say(SAW_MOVE, cell=cell_name(*added))
                if game_logic.winner(self.board) == HUMAN:
                    await self.say(HUMAN_THREAT)
        winner = game_logic.winner(self.board)
        last = ""
        line = game_logic.winning_line(self.board)
        if line:
            last = cell_name(*line[len(line) // 2])
        await self.end(winner, last)
        return 0

    @staticmethod
    def _what_added(before: Board, after: Board) -> Optional[Tuple[int, int]]:
        for r in range(3):
            for c in range(3):
                if before[r][c] == 0 and after[r][c] != 0:
                    return (r, c)
        return None


# ---------------------------------------------------------------------------

def build_display(kind: str, screen: int = 2):
    """头部屏幕。

    dev  = 投到机器人那块屏：左边棋盘（红=机器人 绿=人），右边真实函数调用日志
    real = 只给对局者看的状态屏（display.HeadDisplay，原配色）
    none = 不开屏
    """
    if kind == "none":
        return None
    if kind == "dev":
        import screen_board
        return screen_board.RobotScreen(screen=screen)
    import display as display_mod
    try:
        return display_mod.HeadDisplay()
    except Exception as exc:
        log.warning("开不了屏幕（%s），退回无屏幕模式", exc)
        return None


async def amain(args) -> int:
    pts = points_mod.Points.load(args.points)
    problems = pts.check()
    if problems and not args.allow_bad_points:
        print("点位表有问题，先修好再跑：")
        for p in problems:
            print("  -", p)
        return 2

    screen = build_display(args.display, args.screen)
    if args.stub:
        backend = robot_api.StubBackend(display=screen, quiet=args.quiet_joints,
                                        log_hook=getattr(screen, "post_log", None))
    else:
        import config
        backend = robot_api.McpBackend(config.ROBOT_MCP_URL, config.ROBOT_MCP_TOKEN)

    if args.board:
        try:
            board = parse_board(args.board)
        except ValueError as exc:
            print(f"--board 有问题：{exc}")
            return 2
    else:
        board = game_logic.empty_board()
    robot = robot_api.Robot(backend, pts, arm=args.arm)
    flow = Flow(robot, backend, board=board, demo_human=args.demo_human,
                who_first=args.who_first, quiet=args.quiet, pace=args.pace)

    print(f"点位表：{args.points}（{len(pts.keys())} 个点）")
    print("负责落子的臂：", args.arm)
    if args.pace:
        print(f"每手间隔：{args.pace:.0f} 秒")

    # 有窗口时：工作线程跑棋局，主线程跑 tkinter 的事件循环——
    # tkinter 不占住主线程就不会重绘，所以这两件事必须分开。
    if args.window and screen is not None:
        import threading
        box = {}

        def worker() -> None:
            try:
                box["code"] = asyncio.run(_run_flow(flow, robot))
            finally:
                screen.post_message("本局结束")
                screen.post_close()

        th = threading.Thread(target=worker, daemon=True)
        th.start()
        screen.mainloop()                       # 关窗口就退出
        th.join(timeout=5)
        return int(box.get("code", 0))

    return await _run_flow(flow, robot)


async def _run_flow(flow: "Flow", robot: robot_api.Robot) -> int:
    try:
        return await flow.run()
    except NotImplementedError as exc:
        print("\n这一步还没接真机，接口说明如下：")
        print(" ", exc)
        return 3
    except (TimeoutError, RuntimeError) as exc:
        print(f"\n停下了：{exc}")
        try:
            await robot.finish()
        except Exception:
            pass
        return 1


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    ap = argparse.ArgumentParser(description="井字棋陪伴机器人：一局完整流程")
    ap.add_argument("--stub", action="store_true", help="用替身后端（屏幕当棋盘，不动真机）")
    ap.add_argument("--display", default="dev", choices=["dev", "real", "none"],
                    help="屏幕：dev=机器人那块屏（棋盘+调用日志） real=状态屏 none=不开")
    ap.add_argument("--screen", type=int, default=2,
                    help="投到第几块屏（默认 2 = 第三块，机器人头部那块）")
    ap.add_argument("--points", default="points.json", help="点位表路径")
    ap.add_argument("--board", default="", help="开局局面，9 个字符，1=机器人 2=人 .=空")
    ap.add_argument("--who-first", default="robot", choices=["robot", "human"],
                    help="谁先手（只在空盘时有效）")
    ap.add_argument("--arm", default="left", choices=["left", "right"], help="用哪条臂落子")
    ap.add_argument("--demo-human", action="store_true",
                    help="替身模式下由程序代人下棋，用来跑通整局")
    ap.add_argument("--quiet", action="store_true", help="不打印台词，只打状态")
    ap.add_argument("--pace", type=float, default=0.0,
                    help="每手之间至少隔几秒（默认 0，演示用 15）")
    ap.add_argument("--window", action="store_true",
                    help="开一个窗口显示棋盘（主线程跑 tkinter，棋局在后台线程）")
    ap.add_argument("--quiet-joints", action="store_true", help="不打印关节级调试日志")
    ap.add_argument("--allow-bad-points", action="store_true", help="点位表有问题也照跑")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.WARNING,
                        format="%(levelname)s %(name)s: %(message)s")
    return asyncio.run(amain(args))


if __name__ == "__main__":
    raise SystemExit(main())
