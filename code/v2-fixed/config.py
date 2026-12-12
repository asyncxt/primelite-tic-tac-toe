"""井字棋全局配置：端点、坐标映射、速度、超时。

坐标单位：米（m），坐标系为机器人基座 world_root。

棋盘方向约定（标定时必须现场核对，搞反了整局会“看着能跑、其实全错”）：
    row = 0 最靠近机器人，row 越大越远；
    col = 0 机器人视角最左，col 越大越往右。

标定只需要动这几处：BOARD_ORIGIN / BOARD_DX / BOARD_DY / PIECE_PICKUP，
外加视觉那边的 CELL_PIXEL_ROIS 和 PIXEL_ROW0_AT_BOTTOM。
"""

from __future__ import annotations

from typing import Dict, Tuple

# ---------------------------------------------------------------------------
# MCP 端点（原来散在 motion.py / vision.py 里，各写一份容易改成一半）
# ---------------------------------------------------------------------------
ROBOT_MCP_URL: str = "http://127.0.0.1:8765/mcp"
ROBOT_MCP_TOKEN: str = ""  # ← 原值已从公开仓库移除（见 README「令牌」一节）
PHYSBRAIN_MCP_URL: str = "http://physbrain.example.internal:8824/mcp"
PHYSBRAIN_MCP_TOKEN: str = ""  # ← 原值已从公开仓库移除

# ---------------------------------------------------------------------------
# 棋盘几何：用「原点 + 间距」描述，标定时只需量 4 个数
# ---------------------------------------------------------------------------
# (row=0, col=0) 这一格的中心
BOARD_ORIGIN: Tuple[float, float, float] = (0.40, -0.10, 0.05)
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

# 棋盘上方安全高度（平移时不碰棋子）
ABOVE_BOARD_Z: float = 0.12

# ---------------------------------------------------------------------------
# 取子 / 放子的高度
# ---------------------------------------------------------------------------
# 取子区的接近点（夹爪张开的悬停高度）
PIECE_PICKUP: Tuple[float, float, float] = (0.30, 0.00, 0.08)
# 从接近点再往下降多少才是真正夹住棋子
PICKUP_GRASP_DZ: float = -0.005

# 放子时夹爪停在格心上方多高再松爪（棋子靠自由落体落稳，别把爪子压进棋盘）
# ⚠ 第一版这里误用了 GRASP_Z_OFFSET(-0.04)，等于往下扎了 4cm，会撞棋盘。这个值要现场确认。
PLACE_Z_OFFSET: float = 0.015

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
