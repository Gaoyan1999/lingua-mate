"""Run mlx-whisper on a recording and keep word-level timestamps."""

from __future__ import annotations

import json
import re
from pathlib import Path

DEFAULT_MODEL = "mlx-community/whisper-large-v3-turbo"
# Text Whisper tends to invent from silence or music, learned from video subtitles.
INVENTED = re.compile(
    r"thanks? (you )?for watching|subscribe|subtitles? by|amara\.org|transcribed by",
    re.IGNORECASE,
)


def transcribe(audio: Path, model: str = DEFAULT_MODEL, language: str = "en", glossary: str = "") -> dict:
    import mlx_whisper

    return mlx_whisper.transcribe(
        str(audio),
        path_or_hf_repo=model,
        language=language,
        word_timestamps=True,
        # Stops one bad segment from repeating itself through the rest of a long meeting.
        condition_on_previous_text=False,
        initial_prompt=glossary or None,
        verbose=None,
    )


def words_from_result(result: dict) -> list[dict]:
    """Flatten Whisper segments into one word list, dropping invented and silent segments."""
    words = []
    for segment in result.get("segments", []):
        text = segment.get("text", "").strip()
        if not text or INVENTED.search(text):
            continue
        if segment.get("no_speech_prob", 0) > 0.6 and segment.get("avg_logprob", 0) < -1.0:
            continue
        for word in segment.get("words", []):
            if word.get("word", "").strip():
                words.append({
                    "word": word["word"],
                    "start": float(word["start"]),
                    "end": float(word["end"]),
                    "probability": float(word.get("probability", 1.0)),
                })
    return words


def load_or_transcribe(audio: Path, cache: Path, **kwargs) -> dict:
    """Whisper is the slow step, so reuse the saved result when it exists."""
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    result = transcribe(audio, **kwargs)
    cache.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return result
