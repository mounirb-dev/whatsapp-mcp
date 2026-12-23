"""Speech to text for voice notes, run on this machine.

Voice notes are about as private as messages get, so the audio is never sent to
a transcription service. The only network traffic is faster-whisper fetching
its model the first time it is used.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

_models: dict[str, Any] = {}
# One transcription at a time: each already uses every core it is given.
_lock = asyncio.Lock()


class TranscriptionUnavailable(RuntimeError):
    pass


def _load(name: str) -> Any:
    if name not in _models:
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise TranscriptionUnavailable(
                "transcription needs an extra dependency: "
                'pip install "personal-whatsapp-mcp[transcribe]"'
            ) from exc
        _models[name] = WhisperModel(name, device="cpu", compute_type="int8")
    return _models[name]


def _run(path: Path, name: str, language: str | None) -> dict[str, Any]:
    segments, info = _load(name).transcribe(str(path), language=language, vad_filter=True)
    # segments is lazy: the work happens while joining it.
    text = " ".join(s.text.strip() for s in segments).strip()
    return {"text": text, "language": info.language, "model": name}


async def transcribe(path: Path, name: str, language: str | None = None) -> dict[str, Any]:
    """Transcript of an audio file, remembered beside it for next time."""
    cached = path.with_name(path.name + ".transcript.json")
    async with _lock:
        if cached.is_file():
            saved = json.loads(cached.read_text(encoding="utf-8"))
            if saved.get("model") == name and (not language or saved.get("language") == language):
                return saved
        result = await asyncio.to_thread(_run, path, name, language)
        cached.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return result
