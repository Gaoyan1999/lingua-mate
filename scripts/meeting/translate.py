"""Add Chinese translations and short study notes to sentences with `claude -p`."""

from __future__ import annotations

import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable

CONTEXT_BEFORE = 4  # Earlier sentences sent with each batch, so the model can follow the talk.

PROMPT = """You help a Chinese speaker review an English recording of a workplace meeting or \
small talk between colleagues. The learner did not catch what people said and is studying it at home.
{extra}
For each numbered sentence below, return:
- "translation": natural spoken Chinese (简体中文), not word-for-word. The transcript comes from \
speech recognition and may have mis-heard words; translate what the speaker most likely meant.
- "readThrough": 0-2 notes on why this is hard to catch by ear: linking, reductions \
(gonna, d'ya, kinda), dropped sounds, fillers, fast or mumbled phrasing.
- "vocabulary": 0-2 notes on idioms, slang, phrasal verbs, workplace jargon or useful small-talk phrases.
Each note is {{"original": "<English words>", "explanation": "<short Chinese explanation>"}}. \
Skip obvious words. Empty arrays are fine.

Earlier context (do not translate):
{context}

Sentences:
{sentences}

Reply with only a JSON array, one object per sentence, in order:
[{{"id": "<id>", "translation": "...", "readThrough": [], "vocabulary": []}}]"""


TITLE_PROMPT = """Below is a speech-recognition transcript of a workplace meeting or small talk.
Write a short English title (3-8 words) that says what the talk is mainly about, \
e.g. "Weekend Catch-up and SCP Progress Update". Reply with only the title.

{transcript}"""
TITLE_MAX_CHARS = 15000  # Enough of a long meeting to see its topics, while keeping the call quick.


def suggest_title(chunks: list[dict], model: str = "haiku") -> str:
    transcript = "\n".join(c["sourceText"] for c in chunks)[:TITLE_MAX_CHARS]
    reply = ask_claude(TITLE_PROMPT.format(transcript=transcript), model)
    return reply.strip().splitlines()[0].strip(" \"'*#")


def build_prompt(batch: list[dict], context: list[dict], extra: str) -> str:
    return PROMPT.format(
        extra=f"Background from the learner: {extra}\n" if extra else "",
        context="\n".join(c["sourceText"] for c in context) or "(start of recording)",
        sentences="\n".join(f'{c["id"]}: {c["sourceText"]}' for c in batch),
    )


def parse_reply(reply: str, batch: list[dict]) -> dict[str, dict]:
    match = re.search(r"\[.*\]", reply, re.DOTALL)
    if not match:
        raise ValueError(f"No JSON array in reply: {reply[:200]}")
    expected = {c["id"] for c in batch}
    results = {}
    for item in json.loads(match.group(0)):
        if item.get("id") in expected and str(item.get("translation", "")).strip():
            results[item["id"]] = {
                "translation": item["translation"].strip(),
                "readThrough": _notes(item.get("readThrough")),
                "vocabulary": _notes(item.get("vocabulary")),
            }
    return results


def _notes(value) -> list[dict]:
    if not isinstance(value, list):
        return []
    return [
        {"original": str(n["original"]), "explanation": str(n["explanation"])}
        for n in value
        if isinstance(n, dict) and n.get("original") and n.get("explanation")
    ]


def ask_claude(prompt: str, model: str) -> str:
    completed = subprocess.run(
        [
            "claude", "-p", "--model", model, "--tools", "", "--strict-mcp-config",
            "--no-session-persistence", "--setting-sources", "",
        ],
        input=prompt,
        capture_output=True,
        text=True,
        timeout=300,
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or completed.stdout.strip())
    return completed.stdout


def translate_chunks(
    chunks: list[dict],
    *,
    model: str = "haiku",
    batch_size: int = 20,
    parallel: int = 4,
    extra: str = "",
    on_progress: Callable[[], None] = lambda: None,
) -> None:
    """Fill chunks in place. Chunks that already have a translation are skipped, so runs can resume."""
    index = {c["id"]: i for i, c in enumerate(chunks)}
    todo = [c for c in chunks if not c.get("translation")]
    batches = [todo[i : i + batch_size] for i in range(0, len(todo), batch_size)]

    def run(batch: list[dict]) -> dict[str, dict]:
        first = index[batch[0]["id"]]
        prompt = build_prompt(batch, chunks[max(0, first - CONTEXT_BEFORE) : first], extra)
        for attempt in range(2):
            try:
                return parse_reply(ask_claude(prompt, model), batch)
            except (ValueError, RuntimeError, json.JSONDecodeError, subprocess.TimeoutExpired) as error:
                if attempt == 1:
                    print(f"  batch at {batch[0]['id']} failed: {error}")
        return {}

    done = 0
    with ThreadPoolExecutor(max_workers=parallel) as pool:
        for future in as_completed([pool.submit(run, b) for b in batches]):
            for chunk_id, fields in future.result().items():
                chunks[index[chunk_id]].update(fields)
            done += 1
            print(f"  translated batch {done}/{len(batches)}")
            on_progress()
