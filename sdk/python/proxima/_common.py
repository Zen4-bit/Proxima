"""Response type, errors and request helpers shared by the sync and async clients."""

from typing import Any, Dict, Optional, Tuple

# Seconds; matches the longest wait the gateway allows a web chat.
DEFAULT_TIMEOUT = 360
DEFAULT_RETRIES = 3

NOT_RUNNING = "Cannot connect to Proxima at {base}. Open the Proxima app and make sure the REST API is turned on."
NO_ANSWER = "No answer from Proxima after {timeout}s. The AI may still be busy; try again."
DROPPED = "The connection to Proxima dropped during the request."


class ProximaAPIError(RuntimeError):
    """Proxima answered with an error (bad request, model not available, provider failure...)."""

    def __init__(self, status: int, message: str, data: Any = None):
        super().__init__(f"API error {status}: {message}")
        self.status = status
        self.data = data


class ProximaAuthError(PermissionError):
    """The API key is missing or wrong."""

    def __init__(self, data: Any = None):
        super().__init__(
            "Invalid or missing API key. Copy it from Proxima (Settings → API Key) "
            "or set the PROXIMA_API_KEY environment variable."
        )
        self.status = 401
        self.data = data


class ProximaResponse(str):
    """Answer text (a str) with the reply details as attributes (.model, .provider, .id, ...)."""

    def __new__(cls, data: Optional[dict] = None):
        data = data if isinstance(data, dict) else {}
        choices = data.get("choices") or [{}]
        first = choices[0] if isinstance(choices[0], dict) else {}
        message = first.get("message") or {}
        text = message.get("content") or ""
        obj = super().__new__(cls, text)
        proxima = data.get("proxima") or {}
        obj._data = data
        obj.text = text
        obj.model = data.get("model") or first.get("model") or ""
        obj.id = data.get("id", "")
        obj.finish_reason = first.get("finish_reason") or ""
        obj.response_time_ms = proxima.get("responseTimeMs") or 0
        obj.provider = proxima.get("provider") or obj.model
        obj.function = data.get("function") or proxima.get("function") or ""
        return obj

    def __getnewargs__(self):
        return (self._data,)

    def __repr__(self):
        preview = self.text[:50] + ("..." if len(self.text) > 50 else "")
        return f"ProximaResponse(model={self.model!r}, text={preview!r})"

    def to_dict(self) -> dict:
        return self._data


def api_error(status: int, data: Any) -> Exception:
    if status == 401:
        return ProximaAuthError(data)
    message = ""
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict):
        message = err.get("message") or ""
    elif isinstance(err, str):
        message = err
    return ProximaAPIError(status, message or f"HTTP {status}", data)


def _looks_like_url(value: Any) -> bool:
    return isinstance(value, str) and value.lower().startswith(("http://", "https://"))


def legacy_order(api_key, base_url, timeout, model) -> Tuple[Any, Any, Any, Any]:
    """Accepts the legacy argument order Proxima(base_url, api_key, default_model)."""
    if _looks_like_url(api_key) and not _looks_like_url(base_url):
        api_key, base_url = base_url, api_key
        if isinstance(timeout, str):
            timeout, model = DEFAULT_TIMEOUT, timeout
    return api_key, base_url, timeout, model


def normalize_base_url(base_url: str) -> str:
    base_url = base_url.rstrip("/")
    return base_url if base_url.endswith("/v1") else f"{base_url}/v1"


def endpoint_url(base_v1: str, endpoint: str) -> str:
    """Full URL for an endpoint written either as "/v1/models" or as "/api/status"."""
    ep = endpoint if endpoint.startswith("/") else f"/{endpoint}"
    if ep.startswith("/v1/") or ep == "/v1":
        return f"{base_v1}{ep[3:]}"
    root = base_v1[:-3] if base_v1.endswith("/v1") else base_v1
    return f"{root}{ep}"


def chat_body(default_model: str, message: Optional[str], model: Optional[str], extra: Dict[str, Any]) -> dict:
    body: Dict[str, Any] = {"model": model or default_model}
    if message:
        body["message"] = message
    for key, value in extra.items():
        if value is None or key == "stream":
            continue
        body["from" if key == "from_lang" else key] = value
    return body


def analyze_fields(content: str) -> Dict[str, str]:
    return {"url": content} if _looks_like_url(content.strip()) else {"message": content}
