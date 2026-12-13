"""井字棋全局配置：端点、坐标映射、速度、超时。

坐标单位：米（m），坐标系为机器人基座 world_root。

棋盘方向约定（标定时必须现场核对，搞反了整局会“看着能跑、其实全错”）：
    row = 0 最靠近机器人，row 越大越远；
    col = 0 机器人视角最左，col 越大越往右。

标定只需要动这几处：BOARD_ORIGIN / BOARD_DX / BOARD_DY / PIECE_PICKUP，
外加视觉那边的 CELL_PIXEL_ROIS 和 PIXEL_ROW0_AT_BOTTOM。
"""

from __future__ import annotations

import os
from typing import Dict, Tuple

# ---------------------------------------------------------------------------
# 后端切换：真机 or 虚拟硬件
# ---------------------------------------------------------------------------
# "mcp" = 走真机的 MCP server；"sim" = 走本机的虚拟硬件（sim/ 目录），不连任何服务。
# main.py --sim 会自动切成 "sim"。
BACKEND: str = "mcp"

# ---------------------------------------------------------------------------
# MCP 端点（原来散在 motion.py / vision.py 里，各写一份容易改成一半）
# ---------------------------------------------------------------------------
ROBOT_MCP_URL: str = os.environ.get("ROBOT_MCP_URL", "http://127.0.0.1:8765/mcp")
ROBOT_MCP_TOKEN: str = os.environ.get("ROBOT_MCP_TOKEN", "")
PHYSBRAIN_MCP_URL: str = os.environ.get("PHYSBRAIN_MCP_URL", "")
PHYSBRAIN_MCP_TOKEN: str = os.environ.get("PHYSBRAIN_MCP_TOKEN", "")

# ---------------------------------------------------------------------------
# 桌面高度：桌面不在 z=0，所有「离桌面的高度」都要先加上 TABLE_Z
# ---------------------------------------------------------------------------
# 实机实测：基座到桌面 170mm。以前整份 config 是按「桌面 = z=0」写的，
# 换到那张桌子以后所有高度整体抬 TABLE_Z，不用再逐条改数字。
TABLE_Z: float = 0.170
# 棋盘/垫子比桌面高多少（旧的 0.05 就是这个：棋盘面离桌面 5cm）
BOARD_RISE: float = 0.05

# ---------------------------------------------------------------------------
# 棋盘几何：用「原点 + 间距」描述，标定时只需量 4 个数
# ---------------------------------------------------------------------------
# (row=0, col=0) 这一格的中心
BOARD_ORIGIN: Tuple[float, float, float] = (0.40, -0.10, TABLE_Z + BOARD_RISE)
BOARD_DX: float = 0.05   # row 方向间距（x 增大 = 更远）
BOARD_DY: float = 0.10   # col 方向间距（y 增大 = 更往右）


def _build_cell_centers() -> Dict[Tuple[int, int], Tuple[float, float, float]]:
    return {
        (r, c): (
            BOARD_ORIGIN[0] + BOARD_DX * r,
            BOARD_ORIGIN[1] + BOARD_DY * c,
            BOARD_ORIGIN[2],
        )
        for r in range(3)
        for c in range(3)
    }


CELL_CENTERS: Dict[Tuple[int, int], Tuple[float, float, float]] = _build_cell_centers()

# 棋盘上方安全高度（平移时不碰棋子）——离桌面 12cm
ABOVE_BOARD_Z: float = TABLE_Z + 0.12

# ---------------------------------------------------------------------------
# 取子 / 放子的高度
# ---------------------------------------------------------------------------
# 取子区的接近点（棋子中心，离桌面 8cm 的托架上）
PIECE_PICKUP: Tuple[float, float, float] = (0.30, 0.00, TABLE_Z + 0.08)
# 从接近点再往下降多少才是真正夹住棋子（竖向模式用；横向模式几乎不用）
PICKUP_GRASP_DZ: float = -0.005

# 竖向模式下，放子时夹爪停在格心上方多高再松爪（棋子靠自由落体落稳，别把爪子压进棋盘）
# ⚠ 第一版这里误用了 GRASP_Z_OFFSET(-0.04)，等于往下扎了 4cm，会撞棋盘。这个值要现场确认。
# 横向模式不用这个值：水平插进格子直接松爪，不存在「从上面掉下来」。
PLACE_Z_OFFSET: float = 0.022

# 棋子尺寸（虚拟硬件用它判断有没有叠子、松爪高度够不够）
PIECE_HEIGHT: float = 0.040
PIECE_RADIUS: float = 0.015
BOARD_TOP_Z: float = BOARD_ORIGIN[2]
BOARD_PIECE_Z: float = BOARD_TOP_Z + PIECE_HEIGHT / 2.0
# 取子区的棋子中心高度（默认有个小托架，所以比桌面高）
SUPPLY_PIECE_Z: float = PIECE_PICKUP[2]

# ---------------------------------------------------------------------------
# 接近方式：实机取子时前臂是水平的，夹爪朝正前方平着伸，不是从上面往下扎
# ---------------------------------------------------------------------------
# "lateral"  = 水平插入（实机现在的做法）
# "vertical" = 自上而下（旧版仿真用的，留着做对照）
APPROACH_MODE: str = "lateral"
# 夹爪朝向：正前方。基座在 x≈0，棋盘在 x≈0.40，所以「正前方」是 +x，
# 推进起点在目标的 -x 一侧（靠机器人这一边）。
LATERAL_AXIS: Tuple[float, float, float] = (1.0, 0.0, 0.0)
# 从目标前方多远开始水平推进；太小会擦到目标，太大等于多走一段空程
LATERAL_CLEARANCE: float = 0.06
# 水平推进/退回的速度，和下降一样慢
LATERAL_SPEED: float = 0.08

# ---------------------------------------------------------------------------
# 安全位姿：手臂收起位置（每个动作完成后都回到这里）
# ---------------------------------------------------------------------------
HOME_LEFT: Tuple[float, float, float] = (-0.05, -0.25, 0.35)
HOME_RIGHT: Tuple[float, float, float] = (-0.05, 0.25, 0.35)

# ---------------------------------------------------------------------------
# 夹爪开合宽度（米）
# ---------------------------------------------------------------------------
GRIPPER_CLOSED_WIDTH: float = 0.0
GRIPPER_OPEN_WIDTH: float = 0.04
# 有些版本的 gripper_open 不收 width 参数，传了会报错；默认不传。
# 等确认真机接口支持再改成 True。
GRIPPER_SEND_WIDTH: bool = False

# ---------------------------------------------------------------------------
# 速度档位（0.1 = 慢 / 1.0 = 满速）
# ---------------------------------------------------------------------------
V_TRANSLATE: float = 0.25   # 水平平移（在安全高度上走）
V_ASCEND: float = 0.12      # 上抬
V_DESCEND: float = 0.08     # 下降（靠近棋盘/物体时最慢）

# 每个原子动作后的停稳时间
SETTLE_SEC: float = 0.3
GRIPPER_SETTLE_SEC: float = 0.5

# ---------------------------------------------------------------------------
# 超时与容错
# ---------------------------------------------------------------------------
CALL_TIMEOUT_SEC: float = 60.0          # 单次 MCP 调用超时，卡死要报错不要无限等
WAIT_POLL_SEC: float = 2.0              # 等对手时的采样间隔
WAIT_BOARD_STABLE_READS: int = 3        # 连续几次读数一致才算“对手走完了”
WAIT_OPPONENT_TIMEOUT: float = 120.0    # 等对手上限
MAX_VISION_RETRY: int = 3               # 视觉读数不可信时重试几次

# ---------------------------------------------------------------------------
# 视觉标定
# ---------------------------------------------------------------------------
# 9 个格子在相机画面里的像素矩形 {(row, col): (x0, y0, x1, y1)}。
# 留空 = 按整幅画面九等分（能跑，但透视会让边角误差偏大）。
CELL_PIXEL_ROIS: Dict[Tuple[int, int], Tuple[int, int, int, int]] = {}

# 九等分兜底时，row=0（离机器人最近）在画面的下半部还是上半部。
# 相机是从机器人侧看向棋盘的俯视图，通常最近的一排在画面下方 → True。
PIXEL_ROW0_AT_BOTTOM: bool = True

# 识别模式：
#   "roi"    按 9 格裁开逐格问，每张小图最多一枚棋子 —— 正确，默认；
#   "single" 整图只问红蓝各一次，只在“每种颜色最多一枚”时成立，快但会漏子。
VISION_MODE: str = "roi"

# 裁格时四边各内缩多少（占格子边长的比例），避免邻格棋子渗进来
VISION_CROP_INSET: float = 0.06

# ---------------------------------------------------------------------------
# PhysBrain 1.5 定位服务（真机与虚拟硬件共用同一套调用方式）
# ---------------------------------------------------------------------------
# 送图前把长边缩到这个以内：文档说再大不会更准、只会更慢，还可能被拒（上限 12MB）
PB_MAX_IMAGE_SIDE: int = 1280
# 服务端忙（每组 1 并发）时按 reason 里给的 retry_after_s 重试，最多几次
PB_RETRY_MAX: int = 3
PB_RETRY_WAIT: float = 0.5              # 没给 retry_after_s 时的默认等待
# 标注图存这个目录（文档：标注图是「模型到底看了哪」的唯一证据）。留空=不存
PB_ANNOTATED_DIR: str = ""

# 虚拟 PhysBrain 的「看见」阈值：色块小于这么多像素就当没看见。
# 调大 = 更容易漏检（模拟遮挡/打光差），调小 = 更敏感
SIM_PB_MIN_BLOB_AREA: int = 12

# ---------------------------------------------------------------------------
# 用哪只手落哪一列（真机上右手去够最左列会横跨身体，容易和另一只臂打架）
# ---------------------------------------------------------------------------
ARM_FOR_COL: Dict[int, str] = {0: "left", 1: "right", 2: "right"}

# ---------------------------------------------------------------------------
# 虚拟硬件（sim/）：只用几何算，不渲染图像
# ---------------------------------------------------------------------------
# 手臂按两连杆近似：肩点 + 大臂 L1 + 小臂 L2，够不够得着就用它判
SIM_SHOULDER_LEFT: Tuple[float, float, float] = (0.02, -0.18, 0.28)
SIM_SHOULDER_RIGHT: Tuple[float, float, float] = (0.02, 0.18, 0.28)
SIM_LINK1: float = 0.34
SIM_LINK2: float = 0.32

SIM_ARM_RADIUS: float = 0.030        # 大臂/小臂的粗（碰撞用）
SIM_GRIPPER_RADIUS: float = 0.012    # 末端夹爪的碰撞半径，细一点才伸得进格子
# 夹爪在画面里"看起来"多大：张开的两指比棋子宽，所以它悬在棋子正上方时会把棋子遮住。
# 这是偏悲观的假设（真机取决于位姿），但挡住相机是真实会发生的事，宁可在仿真里先撞一次。
SIM_GRIPPER_VISUAL_RADIUS: float = 0.020
SIM_ARM_ARM_CLEARANCE: float = 0.060  # 两臂之间至少留这么多

# 虚拟相机（俯视棋盘）：画面上下对应 x 远近、左右对应 y
SIM_CAMERA_POS: Tuple[float, float, float] = (0.45, 0.00, 0.55)
SIM_IMAGE_SIZE: Tuple[int, int] = (640, 480)
# 画面覆盖的世界范围：正好是棋盘外沿，这样九等分的格边=棋盘格边
SIM_VIEW_X: Tuple[float, float] = (BOARD_ORIGIN[0] - BOARD_DX / 2,
                                   BOARD_ORIGIN[0] + BOARD_DX * 2 + BOARD_DX / 2)
SIM_VIEW_Y: Tuple[float, float] = (BOARD_ORIGIN[1] - BOARD_DY / 2,
                                   BOARD_ORIGIN[1] + BOARD_DY * 2 + BOARD_DY / 2)

# 松爪时离落点超过这么高，就当“棋子会弹走”报物理错误
SIM_MAX_RELEASE_HEIGHT: float = 0.030

# 每一步插值的步长（越小越不容易“穿模”，也越慢）
SIM_STEP: float = 0.005
