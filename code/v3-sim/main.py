#!/usr/bin/env python3
"""井字棋主循环：视觉 → 决策 → 动作 → 复核。

相对第一版：
- 接上了 display（头部屏幕），tkinter 在主线程，工作线程只投状态；
- 每一步落子后都重新看一次棋盘做自检，棋子没到位就停下而不是继续下（没有调试机会时这是兜底）；
- 等对手改成「连续 N 次读数一致 + 棋子数对上」，不再画面一动就抢跑；
- 超时/异常全部走 Abort：先 stop、再回安全位，然后才退出，手臂不会停在半空；
- 加了 --dry-run：不连机器人也不连相机，用内存棋盘把整条流程跑通，
  电机坏了也能验逻辑（对手可以是随机/最优/你自己）；
- 全程写日志文件 ttt.log，事后能查。

用法：
    python main.py                                   # 真机
    python main.py --dry-run                         # 干跑，对手随机
    python main.py --dry-run --opponent optimal      # 干跑，对手最优（应该下不出胜利）
    python main.py --dry-run --opponent human        # 干跑，对手由你在终端输入
    python main.py --no-display --dry-run            # 无界面
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import random
import sys
import threading
import time
from typing import Any, List, Optional

import config
import game_logic

log = logging.getLogger("ttt")

Board = List[List[int]]
RNG = random.Random()
VERIFY_AFTER_MOVE = True


# ---------------------------------------------------------------------------
# 中止
# ---------------------------------------------------------------------------

class Abort(RuntimeError):
    """这一局没法继续了，必须停下来让人看。"""


def _name(move) -> str:
    return f"{'ABC'[move[0]]}{move[1] + 1}"


# ---------------------------------------------------------------------------
# 硬件 / 视觉 接口
# ---------------------------------------------------------------------------

class RealHardware:
    def __init__(self) -> None:
        import motion           # 延迟导入：干跑时不该因为缺 mcp 包而起不来
        self._motion = motion

    async def go_home(self) -> bool:
        return await self._motion.go_home()

    async def arm(self) -> bool:
        return await self._motion.arm()

    async def stop(self) -> bool:
        return await self._motion.stop()

    async def play_turn(self, row: int, col: int) -> bool:
        return await self._motion.play_turn(row, col)

    async def aclose(self) -> None:
        import backend

        await backend.aclose()


class RealVision:
    def __init__(self) -> None:
        import vision
        self._vision = vision

    async def read_board(self):
        return await self._vision.read_board()

    async def aclose(self) -> None:
        import backend

        await backend.aclose()


class SimOpponent:
    """虚拟硬件模式下的“对手”：轮到蓝方时，直接往仿真里放一枚蓝子。

    虚拟硬件里没有第二个人，但主循环得有人陪着下才能验完整流程，
    所以这里顶替对手，同时保证流程走的是真实的那条路径（读数 → 判断轮次 → 等待稳定）。
    """

    def __init__(self, vision_obj, opponent: str = "optimal",
                 seed: Optional[int] = None) -> None:
        self._vision = vision_obj
        self.opponent = opponent
        self.rng = random.Random(seed)

    async def read_board(self):
        read = await self._vision.read_board()
        if read.ok and self._should_move(read.board):
            await self._opponent_move(read.board)
            read = await self._vision.read_board()
        return read

    async def peek(self):
        """落子自检用：只看不推进。"""
        return await self._vision.read_board()

    async def aclose(self) -> None:
        await self._vision.aclose()

    def _should_move(self, board: Board) -> bool:
        if game_logic.game_over(board):
            return False
        return (game_logic.count(board, game_logic.BLUE)
                < game_logic.count(board, game_logic.RED))

    async def _opponent_move(self, board: Board) -> None:
        import backend

        if self.opponent == "optimal":
            move = game_logic.best_move(board, game_logic.BLUE, self.rng)
        else:
            move = game_logic.random_move(board, game_logic.BLUE, self.rng)
        if move is None:
            return
        try:
            await backend.get_backend().call(
                "admin_place", {"owner": game_logic.BLUE,
                                "row": move[0], "col": move[1]})
            log.info("[虚拟硬件] 对手下 %s", _name(move))
        except Exception as exc:                  # noqa: BLE001
            log.error("对手落子失败：%s", exc)


class Simulation:
    """干跑：内存棋盘同时充当「硬件」和「相机」。"""

    def __init__(self, me: int = game_logic.RED, opponent: str = "random",
                 seed: Optional[int] = None) -> None:
        self.board: Board = game_logic.empty_board()
        self.me = me
        self.opponent = opponent
        self.rng = random.Random(seed)
        self._opponent_pending = False

    # 硬件侧
    async def go_home(self) -> bool:
        await asyncio.sleep(0.05)
        log.info("[干跑] 回安全位")
        return True

    async def arm(self) -> bool:
        await asyncio.sleep(0.02)
        return True

    async def stop(self) -> bool:
        return True

    async def play_turn(self, row: int, col: int) -> bool:
        await asyncio.sleep(0.15)
        try:
            self.board = game_logic.apply_move(self.board, row, col, self.me)
        except ValueError as exc:
            log.error("[干跑] 落子失败：%s", exc)
            return False
        self._opponent_pending = True
        return True

    async def aclose(self) -> None:
        return None

    # 视觉侧
    async def read_board(self):
        await asyncio.sleep(0.02)
        await self._maybe_opponent_move()
        return game_logic.ReadResult(game_logic.clone(self.board), True, "")

    async def peek(self):
        """只看不推进（落子自检用，别顺手把对手的一步也走了）。"""
        return game_logic.ReadResult(game_logic.clone(self.board), True, "")

    async def _maybe_opponent_move(self) -> None:
        if not self._opponent_pending:
            return
        self._opponent_pending = False
        if game_logic.game_over(self.board):
            return
        await asyncio.sleep(0.3)
        opp = 3 - self.me
        if self.opponent == "human":
            move = await asyncio.get_running_loop().run_in_executor(
                None, self._ask_human, opp)
        elif self.opponent == "optimal":
            move = game_logic.best_move(self.board, opp, self.rng)
        else:
            move = game_logic.random_move(self.board, opp, self.rng)
        if move is None:
            return
        self.board = game_logic.apply_move(self.board, move[0], move[1], opp)
        log.info("[干跑] 对手下 %s", _name(move))

    def _ask_human(self, opp: int):
        while True:
            raw = input(f"轮到你（○）了，输入落子，例如 B2：").strip().upper()
            if len(raw) == 2 and raw[0] in "ABC" and raw[1] in "123":
                row, col = "ABC".index(raw[0]), int(raw[1]) - 1
                if self.board[row][col] == 0:
                    return row, col
            print("  格式不对或那格有人了，再来一次")


# ---------------------------------------------------------------------------
# 视觉读数：不可信就重试，还是不可信就中止
# ---------------------------------------------------------------------------

async def read_verified(vis, ui, tries: Optional[int] = None) -> Board:
    tries = tries or config.MAX_VISION_RETRY
    last = "未知原因"
    for attempt in range(1, tries + 1):
        read = await vis.read_board()
        if read.ok:
            return read.board
        last = read.reason
        log.warning("视觉读数不可信（%d/%d）：%s", attempt, tries, last)
        ui.post_message(f"视觉复核 {attempt}/{tries}：{last}")
        await asyncio.sleep(1.0)
    raise Abort(f"连续 {tries} 次读数不可信，最后原因：{last}")


async def wait_opponent(vis, ui, me: int, my_count: int,
                        timeout: Optional[float] = None) -> Board:
    timeout = config.WAIT_OPPONENT_TIMEOUT if timeout is None else timeout
    opp = 3 - me
    deadline = time.monotonic() + timeout
    stable = 0
    prev: Optional[Board] = None

    while time.monotonic() < deadline:
        read = await vis.read_board()
        if not read.ok:
            stable, prev = 0, None
            ui.post_message(f"等对手（视觉还没看清：{read.reason}）")
            await asyncio.sleep(config.WAIT_POLL_SEC)
            continue

        if prev is not None and read.board == prev:
            stable += 1
        else:
            stable, prev = 1, read.board

        if (stable >= config.WAIT_BOARD_STABLE_READS
                and game_logic.count(read.board, opp) == my_count):
            log.info("对手落子稳定，棋盘：\n%s", game_logic.format_board(read.board))
            return read.board

        ui.post_message("等对手落子…")
        await asyncio.sleep(config.WAIT_POLL_SEC)

    raise Abort(f"等了 {timeout:.0f}s 棋盘没稳定，或者对手没下子")


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

async def play(hw, vis, ui, me: int = game_logic.RED) -> int:
    opp = 3 - me
    await hw.go_home()
    ui.post_board(game_logic.empty_board())
    ui.post_turn(me)

    while True:
        board = await read_verified(vis, ui)
        ui.post_board(board)

        result = game_logic.winner(board)
        if result != game_logic.ONGOING:
            ui.post_result(board)
            return result

        mine = game_logic.count(board, me)
        theirs = game_logic.count(board, opp)

        if mine == theirs:
            # ── 我的回合 ──
            move = game_logic.best_move(board, me, RNG)
            if move is None:
                raise Abort("轮到我但棋盘上没有空位")
            log.info("我下 %s，当前棋盘：\n%s", _name(move), game_logic.format_board(board))
            ui.post_message(f"我下 {_name(move)}")

            if not await hw.arm():
                raise Abort("arm 失败，动不了")
            if not await hw.play_turn(move[0], move[1]):
                raise Abort(f"落子 {_name(move)} 的动作没做完")

            expected = game_logic.apply_move(board, move[0], move[1], me)
            ui.post_board(expected)
            ui.post_turn(opp)

            if VERIFY_AFTER_MOVE:
                peek = getattr(vis, "peek", None)
                check = await (peek() if peek else vis.read_board())
                if check.ok and check.board != expected:
                    log.error("落子自检不符：期望 %s / 实得 %s",
                              game_logic.format_board(expected),
                              game_logic.format_board(check.board))
                    ui.post_message("落子自检不符，停下")
                    raise Abort("落子自检不符：棋子没到位，或视觉映射反了")
                if not check.ok:
                    log.warning("落子自检读不到（不影响继续，但要知道）：%s", check.reason)

        elif mine == theirs + 1:
            # ── 对手回合 ──
            ui.post_message("等对手落子…")
            board = await wait_opponent(vis, ui, me, mine)
            ui.post_board(board)
            ui.post_turn(me)

        else:
            raise Abort(f"棋子数异常：红 {game_logic.count(board, 1)} "
                        f"蓝 {game_logic.count(board, 2)}，读数或落子出了问题")


# ---------------------------------------------------------------------------
# 线程编排
# ---------------------------------------------------------------------------

def _worker(hw, vis, ui, status: dict) -> None:
    async def runner() -> None:
        stopped_ok = True
        try:
            result = await play(hw, vis, ui)
            log.info("对局结束，结果 %s", result)
        except Abort as exc:
            stopped_ok = False
            status["aborted"] = True
            log.error("中止：%s", exc)
            ui.post_message(f"中止：{exc}")
        except Exception as exc:                     # noqa: BLE001
            stopped_ok = False
            status["aborted"] = True
            log.exception("未预期异常")
            ui.post_message(f"出错：{exc}")
        finally:
            try:
                await hw.stop()
            except Exception:
                log.exception("stop 失败")
            try:
                await hw.go_home()
            except Exception:
                log.exception("回安全位失败，手臂可能没回去")
            try:
                await hw.aclose()
            except Exception:
                log.exception("断开连接失败")
            ui.post_message("已回安全位，可以断电了" if stopped_ok else "已尝试回安全位，请人工确认手臂")
            ui.post_close()

    try:
        asyncio.run(runner())
    except Exception:
        log.exception("工作线程崩了")
        ui.post_message("程序内部错误，见 ttt.log")
        ui.post_close()


def _setup_logging(path: str) -> None:
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s",
                            "%H:%M:%S")
    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(fmt)
    root.addHandler(stream)
    file_handler = logging.FileHandler(path, encoding="utf-8")
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)


def main(argv: Optional[List[str]] = None) -> int:
    global VERIFY_AFTER_MOVE

    parser = argparse.ArgumentParser(description="Lite 双臂井字棋")
    parser.add_argument("--dry-run", action="store_true", help="不连机器人/相机，纯软件跑流程")
    parser.add_argument("--sim", action="store_true",
                        help="跑虚拟硬件：几何仿真，查碰撞/够不着/遮挡，业务代码一行不改")
    parser.add_argument("--opponent", choices=("random", "optimal", "human"),
                        default="random", help="干跑时的对手")
    parser.add_argument("--seed", type=int, default=None, help="干跑随机种子")
    parser.add_argument("--no-display", action="store_true", help="不要 tkinter 窗口")
    parser.add_argument("--screen", type=int, default=2, help="第几块屏当头部屏，默认 2")
    parser.add_argument("--windowed", action="store_true", help="不全屏")
    parser.add_argument("--no-verify", action="store_true", help="落子后不做视觉自检")
    parser.add_argument("--log", default="ttt.log", help="日志文件")
    args = parser.parse_args(argv)

    _setup_logging(args.log)
    VERIFY_AFTER_MOVE = not args.no_verify

    if args.seed is not None:
        RNG.seed(args.seed)

    import display

    if args.no_display:
        ui: Any = display.NullDisplay()
    else:
        ui = display.HeadDisplay(screen=args.screen, fullscreen=not args.windowed)

    if args.dry_run:
        sim = Simulation(opponent=args.opponent, seed=args.seed)
        hw, vis = sim, sim
        log.info("干跑模式（连虚拟硬件都没有，纯内存棋盘），对手：%s", args.opponent)
    elif args.sim:
        import backend

        config.BACKEND = "sim"
        backend.reset_sim()
        # 仿真不用等真实机械停稳，把节奏调快，一局几秒跑完
        config.SETTLE_SEC = 0.01
        config.GRIPPER_SETTLE_SEC = 0.02
        config.WAIT_POLL_SEC = 0.2
        config.WAIT_BOARD_STABLE_READS = 2
        hw = RealHardware()
        vis = SimOpponent(RealVision(), opponent=args.opponent, seed=args.seed)
        log.info("虚拟硬件模式：几何仿真，查碰撞/够不着/遮挡，对手 %s", args.opponent)
    else:
        hw = RealHardware()
        vis = RealVision()
        log.info("真机模式")

    status: dict = {}
    worker = threading.Thread(target=_worker, args=(hw, vis, ui, status), daemon=False)
    worker.start()
    try:
        ui.mainloop()
    except KeyboardInterrupt:
        log.warning("手动中断")
    worker.join(timeout=60)
    return 1 if status.get("aborted") else 0


if __name__ == "__main__":
    raise SystemExit(main())
