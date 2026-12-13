"""伪代码 → 机器人动作。

你写纯文本，一行一个动词，解释器把这行翻成 motion.py 里的一次调用。

    # demo.script
    home
    open right
    pick right
    move right 0.40 -0.10 0.12
    place right 0 0
    close right
    wait 0.2
    goto 1 1

语法规则：
- `#` 起头的是注释，行内也能用；空行忽略；缩进不敏感
- 动词和参数用空格分开，参数个数和类型当场校验，错了报第几行
- 坐标是米，角度没有（这套机械臂不收姿态）
- 只有 `goto` 跑完整回合（取子→落子→回位），其余都是原子动作

动词表：
    home                     两臂回安全位
    open  [left|right]        张开夹爪，默认 right
    close [left|right]        闭合夹爪，默认 right
    pick  [left|right]        去取子区抓一个子，默认 right
    place <arm> <row> <col>   把子放到 (row,col)，row/col 都是 0..2
    move  <arm> <x> <y> <z>   直接去这个点（走三段式安全路径）
    wait  <秒>                停顿
    goto  <row> <col>         完整一回合，落子到 (row,col)
"""

from __future__ import annotations

import asyncio
import logging
from typing import Callable, Dict, List, Optional, Tuple

import config
import motion

log = logging.getLogger(__name__)

ARMS = ("left", "right")


class ScriptError(ValueError):
    """脚本语法或参数不对。"""


class Step:
    """一行解析完的脚本。"""

    __slots__ = ("line_no", "verb", "args", "raw")

    def __init__(self, line_no: int, verb: str, args: Tuple, raw: str):
        self.line_no = line_no
        self.verb = verb
        self.args = args
        self.raw = raw

    def __str__(self) -> str:
        return f"{self.line_no}: {self.raw}"


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------

def _arm(tok: str, line_no: int) -> str:
    if tok not in ARMS:
        raise ScriptError(f"第 {line_no} 行：臂只能是 left 或 right，看到的是 {tok!r}")
    return tok


def _num(tok: str, what: str, line_no: int) -> float:
    try:
        return float(tok)
    except ValueError:
        raise ScriptError(f"第 {line_no} 行：{what} 要一个数字，看到的是 {tok!r}") from None


def _cell(tok: str, what: str, line_no: int) -> int:
    try:
        v = int(tok)
    except ValueError:
        raise ScriptError(f"第 {line_no} 行：{what} 要 0..2 的整数，看到的是 {tok!r}") from None
    if not 0 <= v <= 2:
        raise ScriptError(f"第 {line_no} 行：{what} 越界，只能是 0..2，看到 {v}")
    return v


def _arity(verb: str, args: List[str], lo: int, hi: int, line_no: int) -> None:
    if not lo <= len(args) <= hi:
        want = f"{lo}" if lo == hi else f"{lo}..{hi}"
        raise ScriptError(f"第 {line_no} 行：{verb} 需要 {want} 个参数，给了 {len(args)} 个")


def _build(line_no: int, verb: str, args: List[str], raw: str) -> Step:
    if verb == "home":
        _arity(verb, args, 0, 0, line_no)
        return Step(line_no, verb, (), raw)

    if verb in ("open", "close", "pick"):
        _arity(verb, args, 0, 1, line_no)
        arm = _arm(args[0], line_no) if args else motion.RIGHT
        return Step(line_no, verb, (arm,), raw)

    if verb == "place":
        _arity(verb, args, 3, 3, line_no)
        return Step(line_no, verb,
                    (_arm(args[0], line_no),
                     _cell(args[1], "row", line_no),
                     _cell(args[2], "col", line_no)), raw)

    if verb == "move":
        _arity(verb, args, 4, 4, line_no)
        return Step(line_no, verb,
                    (_arm(args[0], line_no),
                     _num(args[1], "x", line_no),
                     _num(args[2], "y", line_no),
                     _num(args[3], "z", line_no)), raw)

    if verb == "wait":
        _arity(verb, args, 1, 1, line_no)
        sec = _num(args[0], "秒数", line_no)
        if sec < 0:
            raise ScriptError(f"第 {line_no} 行：wait 的秒数不能是负数")
        return Step(line_no, verb, (sec,), raw)

    if verb == "goto":
        _arity(verb, args, 2, 2, line_no)
        return Step(line_no, verb,
                    (_cell(args[0], "row", line_no), _cell(args[1], "col", line_no)), raw)

    raise ScriptError(f"第 {line_no} 行：不认识的动词 {verb!r}")


def parse(text: str) -> List[Step]:
    """把脚本文本解析成动作列表，顺便把每一行的错都挑出来。"""
    steps: List[Step] = []
    for line_no, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        steps.append(_build(line_no, parts[0].lower(), parts[1:], line))
    if not steps:
        raise ScriptError("脚本里没有任何动作")
    return steps


def load(path) -> List[Step]:
    # utf-8-sig：记事本存 UTF-8 会带 BOM，不去掉的话第一个动词会变成 '\ufeffhome'
    with open(path, "r", encoding="utf-8-sig") as fh:
        return parse(fh.read())


# ---------------------------------------------------------------------------
# 干跑：不连任何后端，只把指令记下来
# ---------------------------------------------------------------------------

class RecordingBackend:
    """冒充 backend，把每次调用和途经点记下来，什么都不真动。"""

    def __init__(self) -> None:
        self.calls: List[Tuple[str, dict]] = []
        self.waypoints: Dict[str, List[Tuple[float, float, float]]] = {a: [] for a in ARMS}

    async def call(self, tool: str, args: dict, timeout: float = 0.0):
        self.calls.append((tool, args))
        pose = (args or {}).get("pose")
        arm = (args or {}).get("arm")
        if pose and arm in self.waypoints:
            self.waypoints[arm].append((float(pose["x"]), float(pose["y"]), float(pose["z"])))
        return {}, ""


def reset_state() -> None:
    """把本地位姿簿归位到安全位，保证每次跑的起点一样。"""
    motion._LAST[motion.LEFT] = tuple(config.HOME_LEFT)
    motion._LAST[motion.RIGHT] = tuple(config.HOME_RIGHT)


# ---------------------------------------------------------------------------
# 执行
# ---------------------------------------------------------------------------

async def _apply(step: Step, dry_run: bool) -> None:
    verb, a = step.verb, step.args
    if verb == "home":
        await motion.go_home()
    elif verb == "open":
        await motion.gripper_open(a[0])
    elif verb == "close":
        await motion.gripper_close(a[0])
    elif verb == "pick":
        await motion.pickup_piece(a[0])
    elif verb == "place":
        await motion.place_piece(a[0], a[1], a[2])
    elif verb == "move":
        await motion.safe_move_to(a[0], a[1], a[2], a[3])
    elif verb == "wait":
        if not dry_run:
            await asyncio.sleep(a[0])
    elif verb == "goto":
        ok = await motion.play_turn(a[0], a[1])
        if not ok:
            raise motion.MotionError(f"回合 ({a[0]},{a[1]}) 没干脆走完")
    else:                                    # 解析阶段就挡住了，走不到这
        raise ScriptError(f"第 {step.line_no} 行：不认识的动词 {verb!r}")


async def execute(steps: List[Step],
                  on_step: Optional[Callable[[Step], None]] = None,
                  dry_run: bool = False) -> RecordingBackend:
    """按顺序执行，中途失败就带着行号报出来，不吞。"""
    reset_state()
    rec = RecordingBackend()

    original = None
    keep_settle = (config.SETTLE_SEC, config.GRIPPER_SETTLE_SEC)
    if dry_run:
        import backend as backend_mod
        original = backend_mod.get_backend
        backend_mod.get_backend = lambda: rec       # motion 每次调用时才取，改了立刻生效
        config.SETTLE_SEC = 0.0
        config.GRIPPER_SETTLE_SEC = 0.0

    try:
        for step in steps:
            log.info("执行 %s", step)
            try:
                await _apply(step, dry_run)
            except motion.MotionError as exc:
                raise ScriptError(f"第 {step.line_no} 行 {step.verb} 失败：{exc}") from exc
            if on_step:
                on_step(step)
    finally:
        if original is not None:
            import backend as backend_mod
            backend_mod.get_backend = original
            config.SETTLE_SEC, config.GRIPPER_SETTLE_SEC = keep_settle

    return rec


def run(steps: List[Step],
        on_step: Optional[Callable[[Step], None]] = None,
        dry_run: bool = False) -> RecordingBackend:
    """同步入口。"""
    return asyncio.run(execute(steps, on_step=on_step, dry_run=dry_run))
