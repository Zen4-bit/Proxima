"""Tools that ask the other AI models in the Proxima app."""
from typing import Annotated

from pydantic import Field

from ._common import fail, short


def register(kit) -> None:
    control = kit.control

    @kit.tool("ai", title="List AI models", read_only=True, summary=lambda p: "List AI models in Proxima")
    def list_ai_models() -> str:
        """AI models the user has connected in the Proxima app (logged-in ChatGPT,
        Claude, Gemini, Perplexity, or API keys)."""
        reply = control.call("list_ai", {}, timeout=30)
        if not reply.get("ok"):
            fail(reply.get("error") or "Could not read the model list.")
        models = reply.get("models") or []
        return "\n".join(f"- {m}" for m in models) if models else "No AI models are connected in Proxima."

    @kit.tool("ai", title="Ask another AI", open_world=True,
              summary=lambda p: f"Ask {p['model']}: {short(p['message'], 60)}")
    def ask_ai(
        model: Annotated[str, Field(description="One of list_ai_models, e.g. 'claude', 'gemini', 'perplexity'.")],
        message: str,
        new_chat: Annotated[bool, Field(description="Start a fresh conversation first.")] = False,
        timeout: int = 300,
    ) -> str:
        """Send a message to another AI model through the Proxima app and return its
        answer. Useful for a second opinion, a code review, or live web research
        (Perplexity)."""
        reply = control.call("ask_ai", {"model": model, "message": message, "new_chat": new_chat},
                             timeout=max(10, min(timeout, 900)))
        if not reply.get("ok"):
            fail(f"{model} did not answer: {reply.get('error') or 'no reason given'}")
        return reply.get("text") or "(empty answer)"

