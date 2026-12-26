"""Pictures for one question. They are made smaller and never saved (SPEC.md Section 18.3)."""

from __future__ import annotations

import io
import warnings
from typing import Literal, cast

from PIL import Image, ImageOps

from jobhelper.app.errors import ApiError
from jobhelper.shared.engines.base import ChatImage

LARGEST_FILE = 8 * 1024 * 1024
LONGEST_SIDE = 2000
_FORMATS = ("PNG", "JPEG", "WEBP")


def prepare_image(data: bytes) -> ChatImage:
    if len(data) > LARGEST_FILE:
        raise ApiError("too_large", "This picture is larger than 8 MB.", status=413)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data), formats=_FORMATS) as opened:
                kind = cast(Literal["PNG", "JPEG", "WEBP"], opened.format)
                picture = ImageOps.exif_transpose(opened)  # Phones save the direction apart.
                picture = picture.convert("RGBA" if _is_clear(picture) else "RGB")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError, Warning) as error:
        raise ApiError(
            "not_an_image", "This isn't a PNG, JPEG or WebP picture.", status=422
        ) from error
    picture.thumbnail((LONGEST_SIDE, LONGEST_SIDE))
    # A new image has only the dots. Place, time and camera stay behind.
    clean = Image.new(picture.mode, picture.size)
    clean.paste(picture)
    if kind == "JPEG":
        clean = clean.convert("RGB")
    file = io.BytesIO()
    clean.save(file, kind, quality=90)
    return ChatImage(
        mime_type=cast(Literal["image/png", "image/jpeg", "image/webp"], f"image/{kind.lower()}"),
        data=file.getvalue(),
    )


def _is_clear(picture: Image.Image) -> bool:
    return picture.mode in ("RGBA", "LA", "PA") or "transparency" in picture.info
