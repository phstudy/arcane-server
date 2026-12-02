"""A bundle's HTTP response: the whole file (a content folder) or its bytes inside the content zip (bundle_store.py)."""

from __future__ import annotations

import asyncio
from pathlib import Path

from aiohttp import web

CHUNK = 1 << 20


class SliceResponse(web.StreamResponse):
    """Bytes [offset, offset + length) of a file, sent whole (a stored zip entry: the bundles of a content zip)."""

    def __init__(self, path: Path, offset: int, length: int, headers=None):
        super().__init__(headers=headers)
        self._span = (path, offset, length)
        self.content_length = length

    async def prepare(self, request: web.BaseRequest):
        writer = await super().prepare(request)
        if request.method == "HEAD":
            return writer
        path, offset, length = self._span
        with path.open("rb") as f:
            await asyncio.to_thread(f.seek, offset)
            left = length
            while left:
                chunk = await asyncio.to_thread(f.read, min(CHUNK, left))
                if not chunk:
                    raise OSError(f"{path}: ends before byte {offset + length}")
                await self.write(chunk)
                left -= len(chunk)
        await self.write_eof()
        return writer


def is_whole_file(span: tuple[Path, int, int]) -> bool:
    path, offset, length = span
    return offset == 0 and path.stat().st_size == length


def bundle_response(span: tuple[Path, int, int], headers=None) -> web.StreamResponse:
    """A FileResponse for a whole file (range requests, ETag as before), else a SliceResponse."""
    if is_whole_file(span):
        return web.FileResponse(span[0], headers=headers)
    return SliceResponse(*span, headers=headers)
