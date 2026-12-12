"""后端选择：真机 MCP 还是虚拟硬件。

motion / vision 都只跟这里拿后端，返回对象只需要有一个
    async call(tool: str, args: dict, timeout: float) -> (data: dict, raw: str)
的方法，失败就抛 errors.BackendError。
所以切真机/虚拟硬件只是 config.BACKEND 一个字段，业务代码一行不用改。
"""

from __future__ import annotations

import logging
from typing import Any, Optional

import config
import errors

log = logging.getLogger(__name__)

_sim: Optional[Any] = None


def get_backend():
    """拿到当前后端（单例）。"""
    global _sim
    if config.BACKEND == "sim":
        if _sim is None:
            from sim.robot import SimBackend
            _sim = SimBackend()
            log.info("后端：虚拟硬件（几何仿真，不连任何服务）")
        return _sim

    import mcpclient          # 延迟导入：干跑时不要求装 mcp
    return mcpclient.get_client(config.ROBOT_MCP_URL, config.ROBOT_MCP_TOKEN, "robot")


def get_physbrain():
    """拿到视觉定位服务。

    注意它和"机器人后端"是两个不同的服务（真机上是两个端点），但仿真里是同一个对象：
    SimBackend 同时冒充机器人和 PhysBrain，因为虚拟相机和虚拟定位本来就是一体。
    """
    if config.BACKEND == "sim":
        return get_backend()

    import mcpclient
    return mcpclient.get_client(config.PHYSBRAIN_MCP_URL,
                                config.PHYSBRAIN_MCP_TOKEN, "physbrain")


def reset_sim() -> None:
    """换一局/重测时清掉仿真状态。"""
    global _sim
    _sim = None


async def aclose() -> None:
    global _sim
    if _sim is not None:
        _sim = None
        return
    try:
        import mcpclient
    except Exception:
        return
    await mcpclient.close_all()
