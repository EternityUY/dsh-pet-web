"""Minimal OpenAI-compatible chat client (DeepSeek by default)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from .config import Config

log = logging.getLogger("petweb.llm")


class LLMError(Exception):
    """Model call failed; the message is safe to show to the local user."""


class LLMClient:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.base_url = config.llm.base_url.rstrip("/")
        self.model = config.llm.model
        self.api_key = config.llm_api_key
        self.http = httpx.AsyncClient(
            timeout=httpx.Timeout(config.llm.timeout_sec, connect=15.0),
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
        )

    @property
    def available(self) -> bool:
        return bool(self.api_key and self.model and self.base_url)

    async def generate(self, system: str, messages: list[dict[str, str]]) -> str:
        if not self.available:
            raise LLMError("还没有配置模型 API Key，请检查 .env 里的 DEEPSEEK_API_KEY")

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": ([{"role": "system", "content": system}] if system else []) + messages,
            "temperature": self.config.llm.temperature,
            "stream": False,
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        url = f"{self.base_url}/chat/completions"

        last_error: Exception | None = None
        for attempt in range(2):
            try:
                response = await self.http.post(url, headers=headers, json=payload)
            except httpx.TimeoutException as exc:
                last_error = exc
                if attempt == 0:
                    log.warning("LLM request timed out; retrying once")
                    await asyncio.sleep(0.8)
                    continue
                raise LLMError("模型响应超时了，稍后再试试吧") from exc
            except httpx.HTTPError as exc:
                last_error = exc
                if attempt == 0:
                    log.warning("LLM request transport error: %s", exc)
                    await asyncio.sleep(0.8)
                    continue
                raise LLMError("连不上模型服务，请稍后再试") from exc

            if response.status_code in (429, 500, 502, 503, 504) and attempt == 0:
                log.warning("LLM HTTP %s; retrying once", response.status_code)
                await asyncio.sleep(1.0)
                continue

            if response.status_code >= 400:
                detail = _error_detail(response)
                log.warning("LLM HTTP %s: %s", response.status_code, detail)
                raise LLMError(f"模型调用失败（HTTP {response.status_code}）：{detail}")

            try:
                data = response.json()
                message = data["choices"][0]["message"]
                content = message.get("content")
                if isinstance(content, list):
                    content = "".join(
                        part.get("text", "")
                        for part in content
                        if isinstance(part, dict)
                    )
                content = (content or "").strip()
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                log.warning("LLM returned an unexpected payload: %s", exc)
                raise LLMError("模型返回了看不懂的内容") from exc

            if not content:
                usage = data.get("usage") if isinstance(data, dict) else None
                log.warning("LLM returned no text (usage=%s)", usage)
                raise LLMError("模型这次没有返回文本，再试一次吧")
            return content

        raise LLMError("模型暂时不可用，请稍后再试") from last_error

    async def close(self) -> None:
        await self.http.aclose()


def _error_detail(response: httpx.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        return response.text.strip()[:300] or "未知错误"
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or error)[:300]
        if error:
            return str(error)[:300]
        detail = data.get("detail") or data.get("message")
        if detail:
            return str(detail)[:300]
    return str(data)[:300]
