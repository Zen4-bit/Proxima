"""Proxima SDK — Synchronous client"""

import time
from typing import Dict, List, Optional

import requests

from ._common import (
    DEFAULT_RETRIES, DEFAULT_TIMEOUT, DROPPED, NO_ANSWER, NOT_RUNNING,
    ProximaResponse, analyze_fields, api_error, chat_body, endpoint_url,
    legacy_order, normalize_base_url,
)
from ._discovery import discover_api_key, discover_rest_port

GET_TIMEOUT = 30


def _never_connected(err: Exception) -> bool:
    """True when the connection was refused, so the request never reached Proxima."""
    reason = err.args[0] if err.args else None
    reason = getattr(reason, "reason", reason)
    return type(reason).__name__ == "NewConnectionError" or "Failed to establish a new connection" in str(err)


class Proxima:
    """Client for the local Proxima gateway."""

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
        api_key, base_url, timeout, model = legacy_order(api_key, base_url, timeout, model)
        self.api_key = api_key or discover_api_key()
        if base_url is None:
            base_url = f"http://127.0.0.1:{discover_rest_port()}"
        self.base_url = normalize_base_url(base_url)
        self.timeout = timeout
        self.default_model = default_model or model
        self.max_retries = max(1, int(max_retries))
        self._session = requests.Session()
        self._session.headers.update({"Content-Type": "application/json"})
        if self.api_key:
            self._session.headers["Authorization"] = f"Bearer {self.api_key}"

    def _endpoint_url(self, endpoint: str) -> str:
        return endpoint_url(self.base_url, endpoint)

    def _call(self, method: str, endpoint: str, body: Optional[dict] = None, timeout: Optional[float] = None) -> dict:
        """Sends one request; only a refused connection is retried, so nothing is sent twice."""
        url = self._endpoint_url(endpoint)
        timeout = self.timeout if timeout is None else timeout
        last = None
        for attempt in range(1, self.max_retries + 1):
            try:
                resp = self._session.request(method, url, json=body, timeout=timeout)
                break
            except requests.exceptions.ConnectTimeout as e:
                last = e
            except requests.exceptions.ConnectionError as e:
                if method != "GET" and not _never_connected(e):
                    raise ConnectionError(DROPPED) from e
                last = e
            except requests.exceptions.Timeout as e:
                raise TimeoutError(NO_ANSWER.format(timeout=timeout)) from e
            except requests.exceptions.RequestException as e:
                raise ConnectionError(f"Request to Proxima failed: {e}") from e
            if attempt < self.max_retries:
                time.sleep(attempt)
        else:
            raise ConnectionError(NOT_RUNNING.format(base=self.base_url)) from last

        try:
            data = resp.json()
        except ValueError:
            data = {}
        if resp.status_code >= 400:
            raise api_error(resp.status_code, data)
        return data if isinstance(data, dict) else {"data": data}

    def _request(self, body: dict) -> dict:
        # Streaming is not supported: an event stream would not parse as JSON.
        body.pop("stream", None)
        return self._call("POST", "/v1/chat/completions", body)

    def _answer(self, body: dict) -> ProximaResponse:
        return ProximaResponse(self._request(body))

    @staticmethod
    def _get_text(response: dict) -> str:
        return ProximaResponse(response).text

    def chat(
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
        return self._answer(body)

    def chat_raw(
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
        return self._request(body)

    def search(self, query: str, model: Optional[str] = None, engine: Optional[str] = None, **kwargs) -> ProximaResponse:
        return self._answer(chat_body(self.default_model, query, model, {"function": "search", "engine": engine, **kwargs}))

    def ddg_search(self, query: str, max_results: int = 8) -> dict:
        return self._request({"model": "auto", "message": query, "function": "ddg_search", "maxResults": max_results})

    def scrape(self, url: str, **kwargs) -> ProximaResponse:
        return self._answer(chat_body("auto", None, None, {"function": "scrape", "url": url, **kwargs}))

    def code(self, task: str, action: str = "generate", language: Optional[str] = None, model: Optional[str] = None, **kwargs) -> ProximaResponse:
        return self._answer(chat_body(self.default_model, task, model, {
            "function": "code", "action": action, "language": language, **kwargs,
        }))

    def translate(self, text: str, to: str = "English", model: Optional[str] = None, from_lang: Optional[str] = None) -> ProximaResponse:
        return self._answer(chat_body(self.default_model, text, model, {"function": "translate", "to": to, "from_lang": from_lang}))

    def brainstorm(self, topic: str, model: Optional[str] = None) -> ProximaResponse:
        return self._answer(chat_body(self.default_model, topic, model, {"function": "brainstorm"}))

    def analyze(self, content: str, question: Optional[str] = None, model: Optional[str] = None) -> ProximaResponse:
        return self._answer(chat_body(self.default_model, None, model, {
            "function": "analyze", "question": question, **analyze_fields(content),
        }))

    def crew(self, task: str, agents: Optional[List[Dict[str, str]]] = None) -> dict:
        return self._request(chat_body("auto", task, None, {"function": "crew", "agents": agents or None}))

    def battle(self, message: str, models: Optional[List[str]] = None) -> dict:
        return self._request({"model": models if models else "all", "message": message})

    def security_audit(self, code: str, language: Optional[str] = None, model: Optional[str] = None) -> ProximaResponse:
        return self._answer(chat_body(self.default_model, None, model, {
            "function": "security_audit", "code": code, "language": language,
        }))

    def models(self) -> List[dict]:
        return self._call("GET", "/v1/models", timeout=GET_TIMEOUT).get("data", [])

    get_models = models

    def get_functions(self) -> dict:
        return self._call("GET", "/v1/functions", timeout=GET_TIMEOUT)

    def get_stats(self) -> dict:
        return self._call("GET", "/v1/stats", timeout=GET_TIMEOUT)

    def status(self) -> dict:
        return self._call("GET", "/api/status", timeout=10)

    def new_conversation(self, provider: str) -> dict:
        return self._call("POST", "/v1/conversations/new", {"provider": provider}, timeout=GET_TIMEOUT)

    def close(self) -> None:
        self._session.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def __repr__(self):
        return f"Proxima(base_url='{self.base_url}', model='{self.default_model}')"
