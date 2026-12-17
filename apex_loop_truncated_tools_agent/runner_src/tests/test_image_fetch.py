import base64
from io import BytesIO
from unittest.mock import patch

import pytest
from mcp.types import ImageContent
from PIL import Image, Jpeg2KImagePlugin, PngImagePlugin

from runner.utils import image_fetch
from runner.utils.mcp import content_blocks_to_messages


def image_data(fmt: str, size: tuple[int, int] = (32, 32), mode: str = "RGB") -> str:
    with Image.new(mode, size) as image, BytesIO() as encoded:
        image.save(encoded, format=fmt)
        return base64.b64encode(encoded.getvalue()).decode("ascii")


@pytest.mark.parametrize(("fmt", "mime"), [("PNG", "image/png"), ("JPEG", "image/jpeg")])
def test_png_and_jpeg_use_actual_mime(fmt: str, mime: str) -> None:
    data = image_data(fmt)
    result = content_blocks_to_messages(
        [ImageContent(type="image", data=data, mimeType="image/gif")],
        "call",
        "read_image",
        "anthropic/test",
        [],
    )
    assert result[0]["content"][-1]["image_url"]["url"] == f"data:{mime};base64,{data}"


def test_jpeg2000_labelled_png_is_omitted_on_both_paths() -> None:
    data = image_data("JPEG2000")
    tool_image = ImageContent(type="image", data=data, mimeType="image/png")
    history = [
        {
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{data}"}}
            ],
        }
    ]
    placeholder = [{"type": "text", "text": image_fetch.ANTHROPIC_IMAGE_OMITTED}]
    with patch.object(Jpeg2KImagePlugin.Jpeg2KImageFile, "_open", side_effect=AssertionError):
        result = content_blocks_to_messages(
            [tool_image], "call", "read_image", "anthropic/test", []
        )
        assert result[0]["content"] == placeholder
        sanitized = image_fetch.apply_anthropic_image_policy(
            history, None, model="anthropic/test"
        )
    assert sanitized[0]["content"] == placeholder
    assert history[0]["content"][0]["type"] == "image_url"


@pytest.mark.parametrize("raw", [b"x" * 12, b"x" * 13])
def test_oversized_input_does_not_reach_pillow(monkeypatch, raw: bytes) -> None:
    monkeypatch.setattr(image_fetch, "MAX_IMAGE_BYTES", 11)
    data = base64.b64encode(raw).decode("ascii")
    with patch.object(image_fetch, "_sniff_image_mime", side_effect=AssertionError):
        assert image_fetch.normalize_mcp_image_for_anthropic(data, downscale=False) is None


def test_pixel_limit_is_enforced_before_loading(monkeypatch) -> None:
    data = image_data("PNG")
    monkeypatch.setattr(image_fetch, "MAX_IMAGE_DECODE_PIXELS", 32 * 32 - 1)
    with patch.object(PngImagePlugin.PngImageFile, "load", side_effect=AssertionError):
        assert image_fetch.normalize_mcp_image_for_anthropic(data, downscale=False) is None


def test_image_just_over_dimension_limit_is_resized() -> None:
    data = image_data("PNG", (8192, 8192), mode="L")
    normalized = image_fetch.normalize_mcp_image_for_anthropic(data, downscale=False)
    assert normalized is not None
    with Image.open(BytesIO(base64.b64decode(normalized[0]))) as resized:
        assert resized.size == (8000, 8000)
