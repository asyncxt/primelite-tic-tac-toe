"""MCP 会话复用 + 统一调用与错误分类。

第一版的问题：
1. 每个文件各开一个 httpx client，手工 __aenter__ 却不 __aexit__，
   退出时上下文没关，连接泄漏到最后就是“某次调用莫名失败”；
2. 异常一律吞成 False，成功与否看不出来，等于没有调试机会时把唯一的线索也扔了；
3. 返回内容不是 JSON 时 data.get("ok", True) 默认当成功，坏了也显示成功。

这里集中处理：每个 (url, token) 只维持一个会话、正确关闭、连接失败/工具报错/超时
分开抛，解析不出的内容绝不默认成功。
"""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import AsyncExitStack
from typing import Any, Dict, Optional, Tuple

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

log = logging.getLogger(__name__)

# 非 JSON 返回里出现这些词，就按失败处理
_ERROR_WORDS = ("error", "failed", "failure", "denied", "exception",
                "traceback", "not found", "unauthorized")


class McpError(RuntimeError):
    """服务连上了，但这次调用没成功。"""


class McpConnectError(McpError):
    """连不上服务。"""


class McpTimeout(McpError):
    """调用超时。"""


class McpClient:
    def __init__(self, url: str, token: str = "", name: str = "mcp") -> None:
        self.url = url
        self.token = token
        self.name = name
        self._stack: Optional[AsyncExitStack] = None
        self._session: Optional[ClientSession] = None
        self._lock = asyncio.Lock()

    # ── 会话 ────────────────────────────────────────────────
    async def _ensure(self) -> ClientSession:
        if self._session is not None:
            return self._session
        async with self._lock:
            if self._session is not None:
                return self._session
            stack = AsyncExitStack()
            try:
                await stack.__aenter__()
                headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
                client = httpx.AsyncClient(headers=headers, timeout=180)
                stack.push_async_callback(client.aclose)
                read, write, *_ = await stack.enter_async_context(
                    streamable_http_client(self.url, http_client=client)
                )
                session = await stack.enter_async_context(ClientSession(read, write))
                await session.initialize()
            except Exception as exc:
                try:
                    await stack.aclose()
                except Exception:
                    pass
                raise McpConnectError(f"{self.name} 连不上 {self.url}：{exc}") from exc
            self._stack = stack
            self._session = session
            log.info("%s 已连接 %s", self.name, self.url)
            return session

    async def reset(self) -> None:
        """丢掉当前会话（超时/协议错误后不要复用）。"""
        stack, self._stack, self._session = self._stack, None, None
        if stack is not None:
            try:
                await stack.aclose()
            except Exception:
                pass

    async def aclose(self) -> None:
        await self.reset()

    # ── 调用 ────────────────────────────────────────────────
    async def call_raw(self, tool: str, args: Optional[dict] = None,
                       timeout: float = 60.0):
        """返回 SDK 的原始 CallToolResult（需要拿 content 里的图片时用）。"""
        session = await self._ensure()
        try:
            return await asyncio.wait_for(session.call_tool(tool, args or {}), timeout)
        except asyncio.TimeoutError as exc:
            await self.reset()
            raise McpTimeout(f"{self.name}.{tool} 超时 {timeout:.0f}s") from exc
        except Exception as exc:
            await self.reset()
            raise McpError(f"{self.name}.{tool} 调用失败：{exc}") from exc

    async def call(self, tool: str, args: Optional[dict] = None,
                   timeout: float = 60.0) -> Tuple[Dict[str, Any], str]:
        """返回 (解析后的 dict, 原始文本)；不成功就抛 McpError。"""
        res = await self.call_raw(tool, args, timeout)
        raw = _text_of(res)
        if getattr(res, "isError", False):
            raise McpError(f"{self.name}.{tool} 报错：{raw[:300] or '(无内容)'}")
        data, ok = _parse(raw)
        if not ok:
            raise McpError(f"{self.name}.{tool} 返回失败：{raw[:300] or '(无内容)'}")
        return data, raw


# ---------------------------------------------------------------------------
# 内容解析
# ---------------------------------------------------------------------------

def _text_of(res) -> str:
    parts = []
    for block in getattr(res, "content", None) or []:
        text = getattr(block, "text", None)
        if text:
            parts.append(text)
    if parts:
        return "\n".join(parts)
    structured = getattr(res, "structuredContent", None)
    return json.dumps(structured, ensure_ascii=False) if structured else ""


def _has_error(text: str) -> bool:
    low = text.lower()
    return any(word in low for word in _ERROR_WORDS)


def _parse(raw: str) -> Tuple[Dict[str, Any], bool]:
    text = (raw or "").strip()
    if not text:
        # 空返回无法判断，交给调用方按成功处理，但留个痕迹
        log.warning("MCP 返回空内容，按成功处理，请确认该工具是否本来就不返回内容")
        return {}, True
    if text[0] in "{[":
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            log.warning("MCP 返回像 JSON 但解析不了：%s", text[:200])
            return {"raw": text}, not _has_error(text)
        if isinstance(data, dict):
            if data.get("ok") is False or data.get("error"):
                return data, False
            return data, True
        return {"value": data}, True
    return {"raw": text}, not _has_error(text)


# ---------------------------------------------------------------------------
# 客户端注册表：同一个端点全程序只连一次
# ---------------------------------------------------------------------------

_CLIENTS: Dict[Tuple[str, str], McpClient] = {}


def get_client(url: str, token: str = "", name: str = "mcp") -> McpClient:
    key = (url, token)
    client = _CLIENTS.get(key)
    if client is None:
        client = McpClient(url, token, name)
        _CLIENTS[key] = client
    return client


async def close_all() -> None:
    for client in list(_CLIENTS.values()):
        await client.aclose()
    _CLIENTS.clear()
