"""Frame/crop storage and image responses."""
from __future__ import annotations

import hashlib
import io
import time
import uuid
from pathlib import Path

from fastapi import Request
from fastapi.responses import Response
from PIL import Image, UnidentifiedImageError

from .problems import Problem


class MediaStore:
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "frames").mkdir(exist_ok=True)
        (self.root / "crops").mkdir(exist_ok=True)

    # ---- writes ------------------------------------------------------------------------
    def save_frame(self, data: bytes, camera_id: str) -> tuple[str, int, int]:
        folder = self.root / "frames" / _safe(camera_id)
        folder.mkdir(parents=True, exist_ok=True)
        name = f"{int(time.time())}-{uuid.uuid4().hex[:8]}.jpg"
        (folder / name).write_bytes(data)
        with Image.open(io.BytesIO(data)) as im:
            width, height = im.size
        return f"frames/{_safe(camera_id)}/{name}", width, height

    def save_crop(self, data: bytes, obs_id: int) -> str:
        folder = self.root / "crops"
        folder.mkdir(exist_ok=True)
        name = f"obs_{obs_id}.jpg"
        (folder / name).write_bytes(data)
        return f"crops/{name}"

    # ---- reads -------------------------------------------------------------------------
    def resolve(self, relative: str | None) -> Path:
        if not relative:
            raise Problem(404, "No image is stored for this item.", code="image_not_found")
        path = (self.root / relative).resolve()
        try:
            path.relative_to(self.root)
        except ValueError:
            raise Problem(404, "Image not found.", code="image_not_found")
        if not path.is_file():
            raise Problem(404, "Image not found.", code="image_not_found")
        return path

    def image_response(self, relative: str | None, request: Request, width: int | None = None) -> Response:
        path = self.resolve(relative)
        stat = path.stat()
        etag = '"' + hashlib.sha256(
            f"{path}:{stat.st_mtime_ns}:{stat.st_size}:{width}".encode()).hexdigest()[:20] + '"'
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag})
        data = path.read_bytes()
        if width:
            try:
                with Image.open(io.BytesIO(data)) as im:
                    im = im.convert("RGB")
                    if im.width > width:
                        h = max(1, round(im.height * width / im.width))
                        im = im.resize((width, h), Image.LANCZOS)
                    buf = io.BytesIO()
                    im.save(buf, format="JPEG", quality=85)
                    data = buf.getvalue()
            except (UnidentifiedImageError, OSError):
                pass
        return Response(content=data, media_type="image/jpeg", headers={
            "ETag": etag, "Cache-Control": "private, max-age=300"})


def _safe(value: str) -> str:
    return "".join(c for c in value if c.isalnum() or c in "-_.") or "unknown"
