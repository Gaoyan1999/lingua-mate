"""Group Whisper words into sentences for study."""

from __future__ import annotations

import re

SENTENCE_END = re.compile(r"[.?!]['\")\]]*$")
CLAUSE_END = re.compile(r"[,;:]['\")\]]*$")
# A period after these is not the end of a sentence.
ABBREVIATIONS = {"mr.", "mrs.", "ms.", "dr.", "st.", "rd.", "vs.", "etc.", "e.g.", "i.e.", "a.m.", "p.m."}

MAX_PAUSE = 1.2  # A silence this long ends a sentence even without punctuation.
SOFT_MAX_SECONDS = 12.0  # Past this, split at the next comma.
HARD_MAX_SECONDS = 20.0  # Past this, split at the next word.


def _ends_sentence(word: str) -> bool:
    token = word.strip().lower()
    # A single letter like "B." is a name initial ("Michael B. Jordan").
    return bool(SENTENCE_END.search(token)) and token not in ABBREVIATIONS and not re.fullmatch(r"[a-z]\.", token)


def split_sentences(words: list[dict]) -> list[dict]:
    sentences: list[dict] = []
    current: list[dict] = []

    def flush() -> None:
        if not current:
            return
        text = "".join(w["word"] for w in current).strip()
        if text:
            sentences.append({
                "start": current[0]["start"],
                "end": current[-1]["end"],
                "text": text,
                # How sure Whisper was, from 0 to 1. Low means mumbled, noisy or guessed.
                "clarity": sum(w.get("probability", 1.0) for w in current) / len(current),
            })
        current.clear()

    for index, word in enumerate(words):
        if current and word["start"] - current[-1]["end"] >= MAX_PAUSE:
            flush()
        current.append(word)

        duration = current[-1]["end"] - current[0]["start"]
        next_word = words[index + 1] if index + 1 < len(words) else None
        if _ends_sentence(word["word"]):
            flush()
        elif duration >= SOFT_MAX_SECONDS and CLAUSE_END.search(word["word"].strip()):
            flush()
        elif duration >= HARD_MAX_SECONDS and next_word is not None:
            flush()
    flush()
    return sentences
