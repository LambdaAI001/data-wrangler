"""Unmasking streamed model text, where a placeholder can arrive split across chunks.

``<PERS`` + ``ON_1> grew fastest`` must reach the user as ``Jane Wanjiru grew fastest``,
so a trailing piece that could still become a placeholder is held back until the next
chunk (or the end of the stream) settles it.
"""

import re
from collections.abc import Awaitable, Callable
from dataclasses import replace

from haystack.dataclasses import StreamingChunk

from app.privacy.vault import PrivacyVault

ChunkCallback = Callable[[StreamingChunk], Awaitable[None]]

# A "<" followed only by characters a placeholder can contain, up to the end of the text.
_PARTIAL_TOKEN = re.compile(r"<[A-Z_0-9]*$")


class StreamUnmasker:
    def __init__(self, vault: PrivacyVault, forward: ChunkCallback) -> None:
        self._vault = vault
        self._forward = forward
        self._held = ""
        self._last: StreamingChunk | None = None

    async def on_chunk(self, chunk: StreamingChunk) -> None:
        if not chunk.content:
            # Tool-call deltas, reasoning or usage: settle held text first, keep order.
            await self.flush()
            await self._forward(_unmask_tool_deltas(chunk, self._vault))
            return
        self._last = chunk
        text = self._held + chunk.content
        partial = _PARTIAL_TOKEN.search(text)
        cut = partial.start() if partial else len(text)
        self._held = text[cut:]
        if cut:
            await self._forward(replace(chunk, content=self._vault.unmask(text[:cut])))

    async def flush(self) -> None:
        """Send any held text (end of the reply, or before a non-text chunk)."""
        if self._held and self._last is not None:
            held, self._held = self._held, ""
            await self._forward(replace(self._last, content=self._vault.unmask(held)))


def _unmask_tool_deltas(chunk: StreamingChunk, vault: PrivacyVault) -> StreamingChunk:
    if not chunk.tool_calls:
        return chunk
    deltas = [
        replace(delta, arguments=vault.unmask(delta.arguments)) if delta.arguments else delta
        for delta in chunk.tool_calls
    ]
    return replace(chunk, tool_calls=deltas)
