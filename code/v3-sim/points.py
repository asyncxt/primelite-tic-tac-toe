"""点位表：把「示教打点」量到的位置存下来，运行时按点位去动。

为什么要有它
------------
录制回放一动位置就废，是因为它记的是关节轨迹，等于把世界坐标焊死在轨迹里。
这里换一种记法：只记**关键点位**（初始位、取子位、九个格心、观察位），
动作形状由程序算，位置由点位给。棋盘挪了 3cm，改点位就行，不用重录动作。

三类点位
--------
    rest      初始/收尾位。开局前和收工后都回这里。
    supply    取子点（瓶盖堆的位置）。
    board     九个格心，键是 "行,列"（0 起的整数，和下棋的 (row, col) 一致）。
    observe   观察位：手臂让开头部相机的位置。

两种表述，同一个点
------------------
    cart    (x, y, z)，单位 mm，原点在机器人基座，x 朝前、y 朝左、z 朝上。
            动作路径按这个算——位置变了只要动这里。
    joints  {关节名: 角度}，单位度。真机拿不到逆解时，用它直接下发。

单位约定：文件里全用 mm 和度，人看着直观；进程序的地方再换成米。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

log = logging.getLogger(__name__)

# 每条臂 8 个电机（左 can0 / 右 can1 各 8 个）。名字按真机 FAULT 日志里的
# left_shoulder_roll 推的，接 MCP 时以实际工具名为准。
JOINTS = (
    "shoulder_pitch",
    "shoulder_roll",
    "shoulder_yaw",
    "elbow_pitch",
    "elbow_roll",
    "wrist_pitch",
    "wrist_roll",
    "gripper",
)
ARMS = ("left", "right")

# 点位表里必须有的键（缺了就在启动时喊，不要跑到一半才发现）
REQUIRED = ("rest", "supply", "observe") + tuple(f"board.{r},{c}" for r in range(3) for c in range(3))


@dataclass
class Point:
    """一个关键点位。"""

    x: float                      # mm
    y: float                      # mm
    z: float                      # mm
    gripper: float = 0.5          # 0=夹紧 1=全开
    joints: Dict[str, float] = field(default_factory=dict)
    note: str = ""

    @property
    def cart_m(self) -> Tuple[float, float, float]:
        """给运动接口用的米制坐标。"""
        return (self.x / 1000.0, self.y / 1000.0, self.z / 1000.0)

    def moved(self, dx: float = 0.0, dy: float = 0.0, dz: float = 0.0) -> "Point":
        """平移出一份新点位（mm）。适应性就靠这个：整体偏了就往这个方向补。"""
        return Point(self.x + dx, self.y + dy, self.z + dz,
                     self.gripper, dict(self.joints), self.note)

    def to_json(self) -> dict:
        out = {"x": round(self.x, 1), "y": round(self.y, 1), "z": round(self.z, 1),
               "gripper": round(self.gripper, 3)}
        if self.joints:
            out["joints"] = {k: round(v, 2) for k, v in self.joints.items()}
        if self.note:
            out["note"] = self.note
        return out

    @staticmethod
    def from_json(d: dict) -> "Point":
        return Point(float(d["x"]), float(d["y"]), float(d["z"]),
                     float(d.get("gripper", 0.5)),
                     {k: float(v) for k, v in (d.get("joints") or {}).items()},
                     str(d.get("note", "")))


class Points:
    """整张点位表。"""

    def __init__(self, data: Dict[str, Point], meta: Optional[dict] = None):
        self._p = data
        self.meta = meta or {}

    # ---- 读写 ----

    @staticmethod
    def load(path: str) -> "Points":
        with open(path, "r", encoding="utf-8-sig") as fh:
            raw = json.load(fh)
        data = {k: Point.from_json(v) for k, v in raw.get("points", {}).items()}
        pts = Points(data, raw.get("meta") or {})
        pts.check()
        return pts

    def save(self, path: str) -> None:
        payload = {
            "meta": self.meta,
            "points": {k: self._p[k].to_json() for k in sorted(self._p)},
        }
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")

    # ---- 取点 ----

    def _r(self, key: str) -> Point:
        if key not in self._p:
            raise KeyError(f"点位表里没有 {key!r}，先跑 tools/record_points.py 打一针")
        return self._p[key]

    @property
    def rest(self) -> Point:
        return self._r("rest")

    @property
    def supply(self) -> Point:
        return self._r("supply")

    @property
    def observe(self) -> Point:
        return self._r("observe")

    def cell(self, row: int, col: int) -> Point:
        return self._r(f"board.{row},{col}")

    def set(self, key: str, point: Point) -> None:
        self._p[key] = point

    def keys(self) -> List[str]:
        return sorted(self._p)

    # ---- 检查 ----

    def check(self) -> List[str]:
        """缺哪些点位、哪些明显不对。返回问题清单，空表示没问题。"""
        problems = []
        for key in REQUIRED:
            if key not in self._p:
                problems.append(f"缺点位 {key}")
                continue
            p = self._p[key]
            if p.z < 0:
                problems.append(f"{key} 的 z 是负数（{p.z}mm），基座下方不该有点位")
            if abs(p.x) > 1200 or abs(p.y) > 1200 or p.z > 1200:
                problems.append(f"{key} 离基座超过 1.2 米（{p.x},{p.y},{p.z}），像是量错了")
        for msg in problems:
            log.warning("点位表：%s", msg)
        return problems

    def offset_all(self, dx: float, dy: float, dz: float) -> None:
        """整体平移一遍——桌子挪了、底座垫高了，用这个一次补全。"""
        for key, p in list(self._p.items()):
            self._p[key] = p.moved(dx, dy, dz)

    def format(self) -> str:
        lines = []
        for key in self.keys():
            p = self._p[key]
            lines.append(f"  {key:<10} ({p.x:7.1f}, {p.y:7.1f}, {p.z:7.1f}) mm  夹爪 {p.gripper:.2f}"
                         + (f"  # {p.note}" if p.note else ""))
        return "\n".join(lines)
