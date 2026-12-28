"""Screenshot and OCR tools."""
import io
import os
from typing import Annotated, Optional

from mcp.server.mcpserver import Image
from pydantic import Field

from ...tools import ocr
from .. import resources
from ..policy import scan_ui
from ._common import fail, resolve_path

_MAX_WIDTH = 1920
_MAX_BYTES = 4 * 1024 * 1024


def image_for_model(path: str) -> tuple[Image, float]:
    """Downscales large screenshots; returns (image, scale)."""
    try:
        from PIL import Image as PILImage
        with PILImage.open(path) as img:
            scale = 1.0
            if img.width > _MAX_WIDTH:
                scale = _MAX_WIDTH / img.width
                img = img.resize((_MAX_WIDTH, int(img.height * scale)))
            buf = io.BytesIO()
            img.convert("RGB").save(buf, format="PNG", optimize=True)
            data = buf.getvalue()
            if len(data) > _MAX_BYTES:
                buf = io.BytesIO()
                img.convert("RGB").save(buf, format="JPEG", quality=80)
                return Image(data=buf.getvalue(), format="jpeg"), scale
            return Image(data=data, format="png"), scale
    except Exception:
        return Image(path=path), 1.0


def _scale_note(scale: float) -> str:
    if scale >= 0.999:
        return ""
    return (f" Shown at {scale:.0%} size; divide image coordinates by {scale:.3f} "
            "to get screen coordinates for mouse_click.")


def register(kit) -> None:
    @kit.tool("screen", title="Screenshot", read_only=True,
              summary=lambda p: f"Screenshot of {p.get('window') or 'the screen'}")
    def screenshot(
        window: Annotated[Optional[str], Field(description="Only this window (part of its title). Empty = whole screen.")] = None,
    ):
        """Take a screenshot of the whole screen or one window and return it as an
        image you can look at."""
        path = resources.capture_path("screen")

        def capture():
            if window:
                c = resources.computer()
                found = c.target(window)
                if found.startswith("Window"):
                    return found
                return c.screenshot(path)
            import pyautogui
            pyautogui.screenshot().save(path)
            return path

        result = resources.on_ui_thread(capture)
        if isinstance(result, str) and result.startswith("Window '"):
            fail(f"No open window has '{window}' in its title. Call list_windows to see the open windows.")
        if not os.path.isfile(path):
            fail(f"Screenshot failed: {result}")
        image, scale = image_for_model(path)
        return [f"Saved: {path}.{_scale_note(scale)}", image]

    @kit.tool("screen", title="Read text on screen", read_only=True, summary=lambda p: "Read text on screen (OCR)")
    def read_screen_text(
        x: Optional[int] = None, y: Optional[int] = None,
        width: Optional[int] = None, height: Optional[int] = None,
        with_positions: Annotated[bool, Field(description="Also return where each text block is.")] = False,
    ) -> str:
        """Read visible text on the screen (or a region) with OCR. Use when an app
        has no accessible controls."""
        def read():
            if None not in (x, y, width, height):
                return ocr.read_region(x, y, width, height)
            return ocr.read_screen()
        result = resources.on_ui_thread(read)
        if not isinstance(result, dict):
            return str(result)
        if result.get("error") and not result.get("text"):
            fail(f"Could not read the screen: {result['error']}")
        text = result.get("text") or "(no text found)"
        if not with_positions:
            return text
        blocks = [f"  '{b.get('text', '')}' at ({b.get('x')},{b.get('y')}) {b.get('width')}x{b.get('height')}"
                  for b in result.get("blocks", [])[:200]]
        return text + "\n\nBlocks:\n" + "\n".join(blocks)

    @kit.tool("screen", title="Read text in image file", read_only=True, summary=lambda p: f"OCR {p['path']}")
    def read_image_text(path: str) -> str:
        """Extract text from an image file with OCR."""
        full = resolve_path(path)
        if not os.path.isfile(full):
            fail(f"Not found: {full}")
        result = ocr.read_image(full)
        if not isinstance(result, dict):
            return str(result)
        if result.get("error") and not result.get("text"):
            fail(f"Could not read the image: {result['error']}")
        return result.get("text") or "(no text found)"

    @kit.tool("screen", title="Find text on screen", read_only=True, summary=lambda p: f"Find '{p['text']}' on screen")
    def find_text_on_screen(text: str) -> list:
        """Find where a piece of text is on screen; returns matches with their
        center coordinates for mouse_click."""
        return resources.on_ui_thread(lambda: ocr.find_text_on_screen(text))

    @kit.tool("desktop", title="Click text on screen", summary=lambda p: f"Click '{p['text']}' on screen",
              risks=lambda p: scan_ui(p["text"]))
    def click_text_on_screen(text: str) -> str:
        """Find text on screen with OCR and click its center with the mouse."""
        match = resources.on_ui_thread(lambda: ocr.click_text(text))
        if not match:
            fail(f"'{text}' was not found on screen.")
        return f"Clicked '{match.get('text')}' at ({match.get('center_x')}, {match.get('center_y')})"
