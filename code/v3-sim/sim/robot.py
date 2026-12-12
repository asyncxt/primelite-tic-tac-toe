"""虚拟硬件：内存里的双臂 + 棋盘 + 棋子 + 相机 + PhysBrain 定位服务。

它冒充真机那套工具（move_pose_linear / gripper_* / arm / stop），加上相机
（get_camera_image）和视觉定位（pb_capabilities / pb_locate），所以 motion.py 和
vision.py 一行不用改，只是拿到的是这个对象而不是网络客户端。

检查的都是「物理错误」：
  - 够不着（两连杆伸展范围）
  - 撞桌面 / 压进棋盘（棋盘当成长方体）
  - 两臂相撞（手臂段之间留最小间距）
  - 一路扫过去的路径撞到已有棋子（插值中间点也查）
  - 空爪放置 → 那一格其实是空的
  - 叠子（往已经有的格子放）
  - 松爪高度太高（棋子会弹走）

视觉这条链**真的走图像**：相机（sim/camera.py）画一张图，定位服务（sim/physbrain.py）
在图里找色块。手臂盖住棋子就是盖住了，于是「视觉被自己挡住」自然出现，不需要特判。
`get_board_state` 只作为自检用的地面真值，业务代码不走它。
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Dict, List, Optional, Tuple

import config
import errors
from sim import camera, physbrain
from sim import world
from sim.world import Vec

log = logging.getLogger(__name__)

LEFT = "left"
RIGHT = "right"
RED = 1
BLUE = 2


@dataclass
class Arm:
    name: str
    shoulder: Vec
    tcp: Vec
    open: bool = True
    holding: Optional[int] = None

    def elbow(self) -> Optional[Vec]:
        return world.ik_elbow(self.shoulder, self.tcp,
                              config.SIM_LINK1, config.SIM_LINK2)


@dataclass
class Piece:
    id: int
    owner: int
    pos: Vec

    @property
    def on_board(self) -> bool:
        return abs(self.pos[2] - config.BOARD_PIECE_Z) < 0.005


def _cell_at(pos: Vec) -> Optional[Tuple[int, int]]:
    for cell, center in config.CELL_CENTERS.items():
        if (abs(pos[0] - center[0]) <= config.BOARD_DX / 2
                and abs(pos[1] - center[1]) <= config.BOARD_DY / 2):
            return cell
    return None


class SimBackend:
    """和 mcpclient.McpClient 同接口：await call(tool, args, timeout) -> (dict, str)。"""

    def __init__(self) -> None:
        self.arms: Dict[str, Arm] = {
            LEFT: Arm(LEFT, tuple(config.SIM_SHOULDER_LEFT), tuple(config.HOME_LEFT)),
            RIGHT: Arm(RIGHT, tuple(config.SIM_SHOULDER_RIGHT), tuple(config.HOME_RIGHT)),
        }
        self.pieces: List[Piece] = []
        self.piece_seq = 0
        self._lock = asyncio.Lock()
        self.move_count = 0
        self.errors: List[str] = []
        self.pb_force_busy = 0          # 置 1 让下一次 pb_locate 返回 busy（自检用）

    # ── 对外接口 ────────────────────────────────────────────
    async def call(self, tool: str, args: Optional[dict] = None,
                   timeout: Optional[float] = None) -> Tuple[dict, str]:
        if tool.startswith("pb_"):
            payload = await self._pb(tool, args or {})
            clean = {k: v for k, v in payload.items() if k != "annotated_base64"}
            return clean, json.dumps(clean, ensure_ascii=False)

        handler = getattr(self, f"_tool_{tool}", None)
        if handler is None:
            raise errors.BackendError(f"虚拟硬件没有 {tool} 这个工具")
        async with self._lock:               # 双臂只能是串行的，和真机一样
            data = await handler(args or {})
        return data, json.dumps(data, ensure_ascii=False)

    # ── 简单工具 ────────────────────────────────────────────
    async def _tool_arm(self, args: dict) -> dict:
        await asyncio.sleep(0.02)
        return {"ok": True}

    async def _tool_stop(self, args: dict) -> dict:
        return {"ok": True}

    async def _tool_get_camera_image(self, args: dict) -> dict:
        jpeg = camera.render(self)
        import base64
        return {"ok": True, "image_base64": base64.b64encode(jpeg).decode(),
                "format": "jpeg", "image": {"width": config.SIM_IMAGE_SIZE[0],
                                            "height": config.SIM_IMAGE_SIZE[1]}}

    # ── 视觉定位（冒充 PhysBrain 1.5 的两个工具）──────────────
    async def _pb(self, tool: str, args: dict) -> dict:
        if tool == "pb_capabilities":
            return physbrain.capabilities()
        if tool != "pb_locate":
            raise errors.BackendError(f"虚拟 PhysBrain 没有 {tool} 这个工具")

        if args.get("image_path"):
            return {"ok": False, "target": args.get("target", ""), "raw": "path refused",
                    "reason": ("image_path 只认服务端 /tmp 下的文件；远程调用请用 "
                               "image_base64")}
        image_b64 = args.get("image_base64") or ""
        if not image_b64:
            return {"ok": False, "target": args.get("target", ""), "raw": "no image",
                    "reason": "pb_locate 需要 image_base64 或服务端 image_path"}

        busy = self.pb_force_busy
        if busy:
            self.pb_force_busy = 0
        return physbrain.locate(image_b64, str(args.get("target", "")),
                                min_area=config.SIM_PB_MIN_BLOB_AREA,
                                force_busy=busy)

    @staticmethod
    def _pb_annotated(payload: dict) -> Optional[str]:
        return payload.get("annotated_base64")

    async def call_raw(self, tool: str, args: Optional[dict] = None,
                       timeout: Optional[float] = None):
        """冒充 MCP 的 content 块返回（vision.capture_image 读的就是这个）。"""
        args = args or {}
        if tool == "get_camera_image":
            data = await self._tool_get_camera_image(args)
            return SimpleNamespace(content=[
                SimpleNamespace(type="image", mimeType="image/jpeg",
                                data=data["image_base64"]),
                SimpleNamespace(type="text",
                                text=json.dumps({k: v for k, v in data.items()
                                                 if k != "image_base64"})),
            ])

        if tool.startswith("pb_"):
            payload = await self._pb(tool, args)
            clean = {k: v for k, v in payload.items() if k != "annotated_base64"}
            blocks = [SimpleNamespace(type="text",
                                      text=json.dumps(clean, ensure_ascii=False))]
            annotated = self._pb_annotated(payload)
            if annotated:
                blocks.append(SimpleNamespace(type="image", mimeType="image/png",
                                              data=annotated))
            return SimpleNamespace(content=blocks)

        data, raw = await self.call(tool, args, timeout)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=raw)])

    # ── 运动 ────────────────────────────────────────────────
    async def _tool_move_pose_linear(self, args: dict) -> dict:
        arm_name = args.get("arm")
        arm = self.arms.get(arm_name)
        if arm is None:
            raise errors.BackendError(f"没有这条手臂：{arm_name!r}")

        pose = args.get("pose") or {}
        try:
            target: Vec = (float(pose["x"]), float(pose["y"]), float(pose["z"]))
        except (KeyError, TypeError, ValueError):
            raise errors.BackendError("move_pose_linear 需要 pose.x/y/z 三个数")

        start = arm.tcp
        distance = world.vlen(world.vsub(target, start))
        steps = max(1, int(distance / max(config.SIM_STEP, 1e-4)))
        steps = min(steps, 400)              # 别让一次超长移动把 CPU 拖死

        for i in range(1, steps + 1):
            point = world.lerp(start, target, i / steps)
            self._check_point(arm, point, part=i / steps)

        if world.vlen(world.vsub(target, start)) > 1e-9:
            self.move_count += 1
        arm.tcp = target
        if arm.holding is not None:
            piece = self._piece(arm.holding)
            if piece is not None:
                piece.pos = target
        return {"ok": True, "tcp": list(target)}

    def _check_point(self, arm: Arm, point: Vec, part: float) -> None:
        """检查插值路径上的一个点。任何一条不过就抛错（arm 状态不变，动作整体作废）。"""
        span = world.vlen(world.vsub(point, arm.shoulder))
        reach_limit = config.SIM_LINK1 + config.SIM_LINK2 - 1e-6
        if span > reach_limit:
            raise errors.BackendError(
                f"{arm.name} 臂够不着 {self._fmt(point)}（超出两连杆伸展范围）")

        if point[2] < 0.005:
            raise errors.BackendError(
                f"{arm.name} 臂在 {self._fmt(point)} 撞到桌面（z={point[2] * 1000:.0f}mm）")

        # 夹爪末端 vs 棋盘
        board_gap = world.point_box_distance(point, world.BOARD_LO, world.BOARD_HI)
        if board_gap < config.SIM_GRIPPER_RADIUS:
            raise errors.BackendError(
                f"{arm.name} 臂末端在 {self._fmt(point)} 压进棋盘"
                f"（离棋盘 {board_gap * 1000:.0f}mm）")

        elbow = arm.elbow()
        if elbow is None:
            # 目标离肩太近，两连杆折起来了：这是姿态退化，不是物理错误，
            # 用肩到末端的连线当近似，继续查碰撞。
            elbow = world.lerp(arm.shoulder, point, 0.5)

        # 小臂：越靠手腕越细，这样末端能伸进格子
        for i in range(11):
            t = i / 10.0
            sample = world.lerp(elbow, point, t)
            radius = config.SIM_ARM_RADIUS + (config.SIM_GRIPPER_RADIUS
                                              - config.SIM_ARM_RADIUS) * t
            gap = world.point_box_distance(sample, world.BOARD_LO, world.BOARD_HI)
            if gap < radius:
                raise errors.BackendError(
                    f"{arm.name} 臂的小臂擦到棋盘（离棋盘 {gap * 1000:.0f}mm < "
                    f"{radius * 1000:.0f}mm）")

        # 大臂 vs 棋盘
        for i in range(6):
            sample = world.lerp(arm.shoulder, elbow, i / 5.0)
            gap = world.point_box_distance(sample, world.BOARD_LO, world.BOARD_HI)
            if gap < config.SIM_ARM_RADIUS:
                raise errors.BackendError(f"{arm.name} 臂的大臂擦到棋盘")

        # 两臂互撞
        other = self.arms[LEFT if arm.name == RIGHT else RIGHT]
        other_elbow = other.elbow()
        if other_elbow is not None:
            d1 = world.segment_segment_distance(elbow, point,
                                                other.shoulder, other_elbow)
            d2 = world.segment_segment_distance(elbow, point,
                                                other_elbow, other.tcp)
            d3 = world.segment_segment_distance(arm.shoulder, elbow,
                                                other_elbow, other.tcp)
            nearest = min(d1, d2, d3)
            if nearest < config.SIM_ARM_ARM_CLEARANCE:
                raise errors.BackendError(
                    f"两臂相撞风险：{arm.name} 臂与另一只臂最近 {nearest * 1000:.0f}mm")

        # 路径扫过已有棋子（只看靠肘侧那一段，末端本来就要伸进去）
        for piece in self.pieces:
            if arm.holding is not None and piece.id == arm.holding:
                continue
            for i in range(7):
                t = i / 10.0
                sample = world.lerp(elbow, point, t)
                if world.vlen(world.vsub(sample, piece.pos)) < (
                        config.SIM_ARM_RADIUS + config.PIECE_RADIUS):
                    raise errors.BackendError(
                        f"{arm.name} 臂扫到棋子 {piece.id}（{self._fmt(piece.pos)}）")

        # 手里的棋子别撞到别的棋子
        if arm.holding is not None:
            for piece in self.pieces:
                if piece.id == arm.holding:
                    continue
                delta = world.vsub(point, piece.pos)
                if (math.hypot(delta[0], delta[1]) < config.PIECE_RADIUS * 2
                        and abs(delta[2]) < config.PIECE_HEIGHT):
                    raise errors.BackendError(
                        f"手里的棋子会撞上棋子 {piece.id}")

    # ── 夹爪 ────────────────────────────────────────────────
    async def _tool_gripper_open(self, args: dict) -> dict:
        arm_name = args.get("arm") or RIGHT
        arm = self.arms.get(arm_name)
        if arm is None:
            raise errors.BackendError(f"没有这条手臂：{arm_name!r}")

        arm.open = True
        if arm.holding is None:
            return {"ok": True, "released": None}

        piece = self._piece(arm.holding)
        if piece is None:
            arm.holding = None
            return {"ok": True, "released": None}

        pos = arm.tcp
        cell = _cell_at(pos)

        # 先把落点算清楚、验完，再真的松爪；中途报错就还夹在手里，别把棋子弄丢
        if cell is None:
            rest_z = config.PIECE_HEIGHT / 2
            if pos[2] - rest_z > config.SIM_MAX_RELEASE_HEIGHT:
                raise errors.BackendError(
                    f"松爪点 {self._fmt(pos)} 不在棋盘上方，掉到桌面会摔"
                    f"（离桌面 {pos[2] * 1000:.0f}mm）")
            arm.holding = None
            piece.pos = (pos[0], pos[1], rest_z)
            self.pieces.remove(piece)
            log.info("[虚拟硬件] 棋子 %d 掉在桌面上（被移除）", piece.id)
            return {"ok": True, "released": piece.id}

        if any(p.id != piece.id and p.on_board and _cell_at(p.pos) == cell
               for p in self.pieces):
            raise errors.BackendError(f"叠子：{cell} 已经有棋子了")

        rest_z = config.BOARD_PIECE_Z
        if pos[2] - rest_z > config.SIM_MAX_RELEASE_HEIGHT:
            raise errors.BackendError(
                f"松爪点比落点高 {(pos[2] - rest_z) * 1000:.0f}mm"
                f"（上限 {config.SIM_MAX_RELEASE_HEIGHT * 1000:.0f}mm），棋子会弹走")

        arm.holding = None
        center = config.CELL_CENTERS[cell]
        piece.pos = (center[0], center[1], rest_z)
        log.info("[虚拟硬件] 棋子 %d 落在 %s（松爪高度 %.0fmm）",
                 piece.id, cell, (pos[2] - rest_z) * 1000)
        return {"ok": True, "released": piece.id, "cell": list(cell)}

    async def _tool_gripper_close(self, args: dict) -> dict:
        arm_name = args.get("arm") or RIGHT
        arm = self.arms.get(arm_name)
        if arm is None:
            raise errors.BackendError(f"没有这条手臂：{arm_name!r}")
        if not arm.open:
            return {"ok": True, "grasped": arm.holding}

        arm.open = False

        # ① 在取子区附近 → 拿一枚新子（取子区视为有无限供应）
        pickup = config.PIECE_PICKUP
        if world.vlen(world.vsub(arm.tcp, pickup)) < 0.04:
            self.piece_seq += 1
            piece = Piece(self.piece_seq, RED, arm.tcp)
            self.pieces.append(piece)
            arm.holding = piece.id
            log.info("[虚拟硬件] 夹到棋子 %d（取子区）", piece.id)
            return {"ok": True, "grasped": piece.id}

        # ② 棋盘上已经有的棋子 → 抓起来（备用，主流程用不到）
        for piece in self.pieces:
            if world.vlen(world.vsub(arm.tcp, piece.pos)) < 0.03:
                arm.holding = piece.id
                piece.pos = arm.tcp
                log.info("[虚拟硬件] 夹起棋盘上的棋子 %d", piece.id)
                return {"ok": True, "grasped": piece.id}

        log.warning("[虚拟硬件] %s 臂空爪闭合（附近没有可夹的东西）", arm.name)
        return {"ok": True, "grasped": None}

    # ── 给视觉用的场景快照 ──────────────────────────────────
    async def _tool_get_board_state(self, args: dict) -> dict:
        camera = tuple(config.SIM_CAMERA_POS)
        blockers: List[Tuple[Vec, float]] = []
        for arm in self.arms.values():
            elbow = arm.elbow()
            if elbow is None:
                continue
            for i in range(9):
                blockers.append((world.lerp(arm.shoulder, elbow, i / 8.0),
                                 config.SIM_ARM_RADIUS * 0.9))
                blockers.append((world.lerp(elbow, arm.tcp, i / 8.0),
                                 config.SIM_ARM_RADIUS * 0.9))
            blockers.append((arm.tcp, config.SIM_GRIPPER_RADIUS))

        points = []
        occluded = []
        for piece in self.pieces:
            if not piece.on_board:
                continue
            cell = _cell_at(piece.pos)
            # 别的棋子会不会挡住这一枚
            local = list(blockers)
            for other in self.pieces:
                if other.id != piece.id and other.on_board:
                    local.append((other.pos, config.PIECE_RADIUS * 1.4))
            if world.ray_blocked(camera, piece.pos, local):
                occluded.append({"owner": piece.owner,
                                 "cell": list(cell) if cell else None})
                continue
            px, py = world.project_to_pixel(piece.pos)
            points.append({"owner": piece.owner, "pixel": [px, py],
                           "cell": list(cell) if cell else None})

        return {
            "ok": True,
            "image_size": list(config.SIM_IMAGE_SIZE),
            "points": points,
            "occluded": occluded,
            "pieces": [{"id": p.id, "owner": p.owner, "pos": list(p.pos),
                        "on_board": p.on_board} for p in self.pieces],
            "arms": {k: {"tcp": list(a.tcp), "holding": a.holding, "open": a.open}
                     for k, a in self.arms.items()},
        }

    # ── 给对手落子用的后门 ──────────────────────────────────
    async def _tool_admin_place(self, args: dict) -> dict:
        """直接把一枚棋子放到格子上（模拟对手下棋，不走机械臂）。"""
        owner = int(args.get("owner", BLUE))
        row = int(args.get("row", -1))
        col = int(args.get("col", -1))
        if not (0 <= row <= 2 and 0 <= col <= 2):
            raise errors.BackendError(f"admin_place 坐标越界 ({row},{col})")
        if any(p.on_board and _cell_at(p.pos) == (row, col) for p in self.pieces):
            raise errors.BackendError(f"admin_place：{row},{col} 已经有棋子")
        center = config.CELL_CENTERS[(row, col)]
        self.piece_seq += 1
        piece = Piece(self.piece_seq, owner,
                      (center[0], center[1], config.BOARD_PIECE_Z))
        self.pieces.append(piece)
        return {"ok": True, "id": piece.id}

    # ── 内部 ────────────────────────────────────────────────
    def _piece(self, piece_id: int) -> Optional[Piece]:
        for piece in self.pieces:
            if piece.id == piece_id:
                return piece
        return None

    @staticmethod
    def _fmt(p: Vec) -> str:
        return f"({p[0] * 1000:.0f},{p[1] * 1000:.0f},{p[2] * 1000:.0f})mm"
