"""Drop sentences Whisper wasn't sure about, and cut them and long silences out of the audio."""

from __future__ import annotations

import subprocess
from pathlib import Path

MIN_CLARITY = 0.4  # Average word confidence; clear speech is around 0.9.
PAD = 0.25  # Audio kept before and after each sentence, so words aren't clipped.
MERGE_GAP = 0.5  # Pauses shorter than this (after padding) stay, so speech sounds natural.


def clear_sentences(sentences: list[dict], min_clarity: float = MIN_CLARITY) -> list[dict]:
    return [s for s in sentences if s["clarity"] >= min_clarity]


def keep_ranges(sentences: list[dict]) -> list[list[float]]:
    ranges: list[list[float]] = []
    for sentence in sentences:
        start, end = max(0.0, sentence["start"] - PAD), sentence["end"] + PAD
        if ranges and start - ranges[-1][1] < MERGE_GAP:
            ranges[-1][1] = max(ranges[-1][1], end)
        else:
            ranges.append([start, end])
    return ranges


def shift_to_trimmed(sentences: list[dict], ranges: list[list[float]]) -> list[dict]:
    """Move sentence times from the original audio to the trimmed audio."""
    offsets = []
    new_start = 0.0
    for start, end in ranges:
        offsets.append((start, end, new_start))
        new_start += end - start

    shifted = []
    for sentence in sentences:
        start, _, new_range_start = next(o for o in offsets if o[0] <= sentence["start"] <= o[1])
        delta = new_range_start - start
        shifted.append({**sentence, "start": sentence["start"] + delta, "end": sentence["end"] + delta})
    return shifted


def cut_audio(source: Path, ranges: list[list[float]], target: Path) -> None:
    # One atrim per range joined by concat. A single aselect expression fails past ~100 ranges.
    parts = [f"[0:a]atrim={start:.3f}:{end:.3f},asetpts=PTS-STARTPTS[p{i}]" for i, (start, end) in enumerate(ranges)]
    joined = "".join(f"[p{i}]" for i in range(len(ranges))) + f"concat=n={len(ranges)}:v=0:a=1[out]"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y", "-i", str(source),
            "-filter_complex", ";".join([*parts, joined]), "-map", "[out]",
            "-c:a", "aac", "-b:a", "96k", str(target),
        ],
        check=True,
    )
