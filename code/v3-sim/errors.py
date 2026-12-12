"""后端错误的公共类型。

单独放一个文件是为了让虚拟硬件（sim）在完全没有 mcp 包的机器上也能跑：
sim 只需要 raise BackendError，不需要 import mcpclient。
"""

from __future__ import annotations


class BackendError(RuntimeError):
    """一次动作没成功（真机工具报错，或虚拟硬件判定违规）。"""


class BackendConnectError(BackendError):
    """连不上后端。"""


class BackendTimeout(BackendError):
    """调用超时。"""
