import asyncio
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastmcp import Client

from wa_mcp import app, transcribe
from wa_mcp.config import Settings
from wa_mcp.store.base import Message
from wa_mcp.store.sqlite import SQLiteStore
from wa_mcp.whatsapp.client import WhatsApp


class Downloader:
    def __init__(self, blob):
        self.blob, self.calls = blob, 0

    async def download_any(self, body):
        self.calls += 1
        return self.blob


@pytest.fixture
async def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("WA_DATA_DIR", str(tmp_path))
    store = SQLiteStore(tmp_path / "wa.db")
    await store.connect()

    async def add(message_id, kind, mime, blob):
        await store.upsert_message(Message(
            message_id=message_id, chat_jid="1@s.whatsapp.net", sender_jid="1@s.whatsapp.net",
            ts=1, type=kind, media_meta={"mimetype": mime}, raw_proto=b""
            if blob is None else b"\x1a\x00"))
        wa = WhatsApp.__new__(WhatsApp)
        wa.store, wa._client = store, Downloader(blob)
        monkeypatch.setattr(app, "RT", type("R", (), {"wa": wa, "store": store, "settings": Settings()})())
        return wa

    yield add
    await store.close()


@pytest.mark.parametrize("kind,mime,block,ext", [
    ("image", "image/jpeg", "image", ".jpg"),
    ("audio", "audio/ogg; codecs=opus", "audio", ".ogg"),
    ("document", "application/pdf", "resource", ".pdf"),
])
async def test_download_returns_content_and_saves_file(setup, kind, mime, block, ext):
    wa = await setup("m1", kind, mime, b"payload")
    async with Client(app.mcp) as client:
        first = await client.call_tool("wa_download_media", {"message_id": "m1"})
        await client.call_tool("wa_download_media", {"message_id": "m1"})

    assert [c.type for c in first.content] == ["text", block]
    path = Path(first.structured_content["path"])
    assert path.suffix == ext and path.read_bytes() == b"payload"
    assert wa._client.calls == 1  # second call served from disk


async def test_hostile_message_id_stays_inside_the_cache(setup, tmp_path):
    wa = await setup("../../evil", "image", "image/png", b"x")
    path = await wa.media_file("../../evil")
    assert path.parent == tmp_path / "media"


async def test_unknown_message_has_no_media(setup):
    await setup("m1", "image", "image/png", b"x")
    async with Client(app.mcp) as client:
        result = await client.call_tool("wa_download_media", {"message_id": "nope"})
    assert result.structured_content["ok"] is False


async def test_transcribe_audio_runs_once_and_is_cached(setup, monkeypatch):
    calls = []

    def fake(path, name, language):
        calls.append(path)
        return {"text": "hola", "language": "es", "model": name}

    monkeypatch.setattr(transcribe, "_run", fake)
    monkeypatch.setattr(transcribe, "_new_worker", lambda: ThreadPoolExecutor(1))
    monkeypatch.setattr(transcribe, "_worker", None)
    await setup("m1", "audio", "audio/ogg; codecs=opus", b"payload")
    async with Client(app.mcp) as client:
        first = await client.call_tool("wa_transcribe_audio", {"message_id": "m1"})
        await client.call_tool("wa_transcribe_audio", {"message_id": "m1"})

    assert first.structured_content["text"] == "hola" and len(calls) == 1


async def test_transcribe_rejects_non_audio(setup):
    await setup("m1", "image", "image/png", b"x")
    async with Client(app.mcp) as client:
        result = await client.call_tool("wa_transcribe_audio", {"message_id": "m1"})
    assert result.structured_content == {"ok": False, "error": "that message is not audio"}


async def test_transcription_worker_exits_when_idle(monkeypatch):
    monkeypatch.setattr(transcribe, "IDLE_SECONDS", 0.05)
    monkeypatch.setattr(transcribe, "_new_worker", lambda: ThreadPoolExecutor(1))
    monkeypatch.setattr(transcribe, "_worker", None)
    monkeypatch.setattr(transcribe, "_run", lambda path, name, language: {"text": "hola"})

    assert await transcribe._in_worker(Path("a.ogg"), "small", None) == {"text": "hola"}
    assert transcribe._worker is not None
    await asyncio.sleep(0.2)
    assert transcribe._worker is None


async def test_transcribe_says_what_to_install(setup, monkeypatch):
    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    monkeypatch.setattr(transcribe, "_models", {})
    # A thread, so that the patched modules are the ones the worker sees.
    monkeypatch.setattr(transcribe, "_new_worker", lambda: ThreadPoolExecutor(1))
    monkeypatch.setattr(transcribe, "_worker", None)
    await setup("m1", "audio", "audio/ogg", b"payload")
    async with Client(app.mcp) as client:
        result = await client.call_tool("wa_transcribe_audio", {"message_id": "m1"})
    assert "[transcribe]" in result.structured_content["error"]
