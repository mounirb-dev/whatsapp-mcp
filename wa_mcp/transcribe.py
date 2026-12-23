"""Speech to text for voice notes, run on this machine.

Voice notes are about as private as messages get, so the audio is never sent to
a transcription service. The only network traffic is faster-whisper fetching
its model the first time it is used.
"""
from __future__ import annotations

import asyncio
import json
import multiprocessing
from concurrent.futures import Executor, ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path
from typing import Any

# The model holds hundreds of MB, so it lives in a worker process that exits
# after this long without work. Exiting is the only way to return all of it:
# freeing the model in-process leaves the allocator holding on to much of it.
IDLE_SECONDS = 60.0

_models: dict[str, Any] = {}
# One transcription at a time: each already uses every core it is given.
_lock = asyncio.Lock()
_worker: Executor | None = None
_idle_timer: asyncio.TimerHandle | None = None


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


def _new_worker() -> Executor:
    # spawn, not fork: the parent runs threads (and the WhatsApp Go runtime).
    return ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn"))


def unload() -> None:
    """Stop the worker, if any, and with it the memory the model takes."""
    global _worker, _idle_timer
    if _idle_timer is not None:
        _idle_timer.cancel()
        _idle_timer = None
    if _worker is not None:
        _worker.shutdown(wait=False)
        _worker = None


async def _in_worker(path: Path, name: str, language: str | None) -> dict[str, Any]:
    global _worker, _idle_timer
    if _idle_timer is not None:
        _idle_timer.cancel()
        _idle_timer = None
    if _worker is None:
        _worker = _new_worker()
    loop = asyncio.get_running_loop()
    try:
        return await loop.run_in_executor(_worker, _run, path, name, language)
    except BrokenProcessPool as exc:
        unload()
        raise RuntimeError("the transcription process died, possibly out of memory") from exc
    finally:
        if _worker is not None:
            _idle_timer = loop.call_later(IDLE_SECONDS, unload)


async def transcribe(path: Path, name: str, language: str | None = None) -> dict[str, Any]:
    """Transcript of an audio file, remembered beside it for next time."""
    cached = path.with_name(path.name + ".transcript.json")
    async with _lock:
        if cached.is_file():
            saved = json.loads(cached.read_text(encoding="utf-8"))
            if saved.get("model") == name and (not language or saved.get("language") == language):
                return saved
        result = await _in_worker(path, name, language)
        cached.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return result
