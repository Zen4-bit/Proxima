"""Proxima SDK — Async client"""

import asyncio
from typing import Any, Dict, List, Optional

try:
    import aiohttp  # type: ignore
except ImportError:
    aiohttp = None

from ._common import (
    DEFAULT_RETRIES, DEFAULT_TIMEOUT, DROPPED, NO_ANSWER, NOT_RUNNING,
    ProximaResponse, analyze_fields, api_error, chat_body, endpoint_url,
    legacy_order, normalize_base_url,
)
from ._discovery import discover_api_key, discover_rest_port

GET_TIMEOUT = 30
NEEDS_AIOHTTP = "aiohttp is required for the async client. Install it with: pip install aiohttp"


def _never_connected_errors() -> tuple:
    """aiohttp errors raised before the request reached Proxima (safe to send again)."""
    errors = [aiohttp.ClientConnectorError]
    if hasattr(aiohttp, "ConnectionTimeoutError"):
        errors.append(aiohttp.ConnectionTimeoutError)
    return tuple(errors)


class AsyncProxima:
    """Async client with the same methods as Proxima; every call is awaited."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout: int = DEFAULT_TIMEOUT,
        model: str = "auto",
        *,
        default_model: Optional[str] = None,
        max_retries: int = DEFAULT_RETRIES,
    ):
        if aiohttp is None:
            raise ImportError(NEEDS_AIOHTTP)
        api_key, base_url, timeout, model = legacy_order(api_key, base_url, timeout, model)
        self.api_key = api_key or discover_api_key()
        if base_url is None:
            base_url = f"http://127.0.0.1:{discover_rest_port()}"
        self.base_url = normalize_base_url(base_url)
        self.timeout = timeout
        self.default_model = default_model or model
        self.max_retries = max(1, int(max_retries))
        self._session = None

    async def _get_session(self):
        if self._session is None or self._session.closed:
            headers = {"Content-Type": "application/json"}
            if self.api_key:
                headers["Authorization"] = f"Bearer {self.api_key}"
            self._session = aiohttp.ClientSession(headers=headers)
        return self._session

    def _endpoint_url(self, endpoint: str) -> str:
        return endpoint_url(self.base_url, endpoint)

    async def _call(self, method: str, endpoint: str, body: Optional[dict] = None, timeout: Optional[float] = None) -> dict:
        """Sends one request; only a refused connection is retried, so nothing is sent twice."""
        session = await self._get_session()
        url = self._endpoint_url(endpoint)
        timeout = self.timeout if timeout is None else timeout
        limit = aiohttp.ClientTimeout(total=timeout)
        last = None
        for attempt in range(1, self.max_retries + 1):
            try:
                async with session.request(method, url, json=body, timeout=limit) as resp:
                    try:
                        data = await resp.json(content_type=None)
                    except (ValueError, aiohttp.ContentTypeError):
                        data = {}
                    if resp.status >= 400:
                        raise api_error(resp.status, data)
                    return data if isinstance(data, dict) else {"data": data}
            except _never_connected_errors() as e:
                last = e
            except asyncio.TimeoutError as e:
                raise TimeoutError(NO_ANSWER.format(timeout=timeout)) from e
            except aiohttp.ClientConnectionError as e:
                if method != "GET":
                    raise ConnectionError(DROPPED) from e
                last = e
            if attempt < self.max_retries:
                await asyncio.sleep(attempt)
        raise ConnectionError(NOT_RUNNING.format(base=self.base_url)) from last

    async def _request(self, body: dict) -> dict:
        # Streaming is not supported: an event stream would not parse as JSON.
        body.pop("stream", None)
        return await self._call("POST", "/v1/chat/completions", body)

    async def _answer(self, body: dict) -> ProximaResponse:
        return ProximaResponse(await self._request(body))

    @staticmethod
    def _get_text(response: dict) -> str:
        return ProximaResponse(response).text

    async def chat(
        self,
        message: str = "",
        model: Optional[str] = None,
        stream: bool = False,  # ignored; answers arrive complete
        thinking_level: Optional[str] = None,
        reasoning_effort: Optional[str] = None,
        function: Optional[str] = None,
        **kwargs,
    ) -> ProximaResponse:
        body = chat_body(self.default_model, message, model, {
            "function": function, "thinking_level": thinking_level,
            "reasoning_effort": reasoning_effort, **kwargs,
        })
        return await self._answer(body)

    async def chat_raw(
        self,
        message: str = "",
        model: Optional[str] = None,
        thinking_level: Optional[str] = None,
        reasoning_effort: Optional[str] = None,
        **kwargs,
    ) -> dict:
        body = chat_body(self.default_model, message, model, {
            "thinking_level": thinking_level, "reasoning_effort": reasoning_effort, **kwargs,
        })
        return await self._request(body)

    async def search(self, query: str, model: Optional[str] = None, engine: Optional[str] = None, **kwargs) -> ProximaResponse:
        return await self._answer(chat_body(self.default_model, query, model, {"function": "search", "engine": engine, **kwargs}))

    async def ddg_search(self, query: str, max_results: int = 8) -> dict:
        return await self._request({"model": "auto", "message": query, "function": "ddg_search", "maxResults": max_results})

    async def scrape(self, url: str, **kwargs) -> ProximaResponse:
        return await self._answer(chat_body("auto", None, None, {"function": "scrape", "url": url, **kwargs}))

    async def code(self, task: str, action: str = "generate", language: Optional[str] = None, model: Optional[str] = None, **kwargs) -> ProximaResponse:
        return await self._answer(chat_body(self.default_model, task, model, {
            "function": "code", "action": action, "language": language, **kwargs,
        }))

    async def translate(self, text: str, to: str = "English", model: Optional[str] = None, from_lang: Optional[str] = None) -> ProximaResponse:
        return await self._answer(chat_body(self.default_model, text, model, {"function": "translate", "to": to, "from_lang": from_lang}))

    async def brainstorm(self, topic: str, model: Optional[str] = None) -> ProximaResponse:
        return await self._answer(chat_body(self.default_model, topic, model, {"function": "brainstorm"}))

    async def analyze(self, content: str, question: Optional[str] = None, model: Optional[str] = None) -> ProximaResponse:
        return await self._answer(chat_body(self.default_model, None, model, {
            "function": "analyze", "question": question, **analyze_fields(content),
        }))

    async def crew(self, task: str, agents: Optional[List[Dict[str, Any]]] = None) -> dict:
        return await self._request(chat_body("auto", task, None, {"function": "crew", "agents": agents or None}))

    async def battle(self, message: str, models: Optional[List[str]] = None) -> dict:
        return await self._request({"model": models if models else "all", "message": message})

    async def security_audit(self, code: str, language: Optional[str] = None, model: Optional[str] = None) -> ProximaResponse:
        return await self._answer(chat_body(self.default_model, None, model, {
            "function": "security_audit", "code": code, "language": language,
        }))

    async def models(self) -> list:
        return (await self._call("GET", "/v1/models", timeout=GET_TIMEOUT)).get("data", [])

    get_models = models

    async def get_functions(self) -> dict:
        return await self._call("GET", "/v1/functions", timeout=GET_TIMEOUT)

    async def get_stats(self) -> dict:
        return await self._call("GET", "/v1/stats", timeout=GET_TIMEOUT)

    async def status(self) -> dict:
        return await self._call("GET", "/api/status", timeout=10)

    async def new_conversation(self, provider: str) -> dict:
        return await self._call("POST", "/v1/conversations/new", {"provider": provider}, timeout=GET_TIMEOUT)

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.close()

    def __repr__(self):
        return f"AsyncProxima(base_url='{self.base_url}', model='{self.default_model}')"
