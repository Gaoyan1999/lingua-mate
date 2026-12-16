"""Turn a recording into a study lesson: transcribe, split into sentences, translate, add to the web library.

Unclear sentences and long silences are cut out, and the lesson is named after what was said.

Usage: uv run scripts/meeting/replay.py <recording> [<recording> ...] [--title ...] [--context ...]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from sentences import split_sentences
from transcribe import DEFAULT_MODEL, load_or_transcribe, words_from_result
from translate import suggest_title, translate_chunks
from trim import MIN_CLARITY, clear_sentences, cut_audio, keep_ranges, shift_to_trimmed

ROOT = Path(__file__).resolve().parents[2]
# The same working folder the rest of Lingua Mate uses: registry.json, materials/, plus raw/ for recordings.
DEFAULT_LIBRARY = Path(os.environ.get("LINGUA_MATE_LIBRARY") or "/Users/daniel/tools/test-lingua-mate")
WEB_DATA = ROOT / "assets" / "vite-template" / "public" / "data"
WEB_MEDIA = ROOT / "assets" / "vite-template" / "public" / "media"

BROWSER_AUDIO = {".m4a", ".mp3", ".wav", ".aac"}
BROWSER_VIDEO = {".mp4", ".webm", ".mov", ".m4v"}


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "recording"


def duration_of(media: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(media)],
        capture_output=True, text=True, check=True,
    )
    return float(out.stdout.strip())


def recorded_at(media: Path) -> str:
    """When the recording was made, from its creation_time tag, else the file's modified time."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format_tags=creation_time", "-of", "csv=p=0", str(media)],
        capture_output=True, text=True,
    )
    if out.stdout.strip():
        return out.stdout.strip()
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(media.stat().st_mtime))


def import_media(source: Path, target_stem: Path) -> Path:
    """Copy the recording, converted to m4a if the browser can't play the original."""
    suffix = source.suffix.lower()
    if suffix in BROWSER_AUDIO | BROWSER_VIDEO:
        target = target_stem.with_suffix(suffix)
        if not target.exists():
            shutil.copy2(source, target)
        return target
    target = target_stem.with_suffix(".m4a")
    if not target.exists():
        subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(source), "-vn", "-c:a", "aac", "-b:a", "96k", str(target)],
            check=True,
        )
    return target


def build_chunks(sentences: list[dict], previous: list[dict]) -> list[dict]:
    # Keep earlier translations when the same sentence comes out again, so reruns resume.
    done = {c["sourceText"]: c for c in previous if c.get("translation")}
    chunks = []
    for number, sentence in enumerate(sentences, start=1):
        old = done.get(sentence["text"], {})
        chunks.append({
            "id": f"s{number:04d}",
            "start": round(sentence["start"], 2),
            "end": round(sentence["end"], 2),
            "sourceText": sentence["text"],
            "translation": old.get("translation", ""),
            "readThrough": old.get("readThrough", []),
            "vocabulary": old.get("vocabulary", []),
        })
    return chunks


def link(target: Path, link_path: Path) -> None:
    link_path.parent.mkdir(parents=True, exist_ok=True)
    if link_path.is_symlink() or link_path.exists():
        link_path.unlink()
    link_path.symlink_to(target)


def register(library: Path, lesson: dict, slug: str, media: Path, lesson_path: Path, recorded: str) -> None:
    registry_path = library / "registry.json"
    registry = json.loads(registry_path.read_text(encoding="utf-8")) if registry_path.exists() else {"lessons": []}
    entry = {
        "id": slug,
        "title": lesson["media"]["title"],
        "lessonPath": f"/data/lessons/{slug}.json",
        "mediaType": lesson["media"]["type"],
        "duration": lesson["media"]["duration"],
        "source": "English",
        "target": "Chinese",
        "recordedAt": recorded,
    }
    registry["lessons"] = [e for e in registry["lessons"] if e["id"] != slug] + [entry]
    # Newest recording first in the library.
    registry["lessons"].sort(key=lambda e: e.get("recordedAt", ""), reverse=True)
    registry_path.write_text(json.dumps(registry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    link(registry_path, WEB_DATA / "registry.json")
    link(lesson_path, WEB_DATA / "lessons" / f"{slug}.json")
    link(media, WEB_MEDIA / media.name)


def material_slug(library: Path, title: str, raw_key: str) -> str:
    """A slug from the title, with a number added if another recording already has that title."""
    base = slugify(title)
    for number in range(1, 100):
        slug = base if number == 1 else f"{base}-{number}"
        lesson_path = library / "materials" / slug / "lesson.json"
        if not lesson_path.exists() or json.loads(lesson_path.read_text(encoding="utf-8")).get("raw") == raw_key:
            return slug
    raise SystemExit(f"Too many lessons titled {title!r}")


def process(source: Path, args: argparse.Namespace) -> None:
    started = time.monotonic()
    library = args.library
    # The original recording and Whisper result live under raw/, keyed by the file name,
    # so reruns find them even though the lesson is named after its content.
    raw_key = slugify(source.stem)
    raw = library / "raw" / raw_key
    raw.mkdir(parents=True, exist_ok=True)
    original = import_media(source, raw / "original")
    meta_path = raw / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    whisper_cache = raw / "whisper.json"
    if args.retranscribe:
        whisper_cache.unlink(missing_ok=True)

    print(f"Transcribing {source.name} with {args.whisper_model}...")
    result = load_or_transcribe(original, whisper_cache, model=args.whisper_model, glossary=args.glossary)
    sentences = split_sentences(words_from_result(result))
    if not args.keep_all:
        total = len(sentences)
        sentences = clear_sentences(sentences, args.min_clarity)
        print(f"  dropped {total - len(sentences)} unclear sentences")
    print(f"  {len(sentences)} sentences ({time.monotonic() - started:.0f}s)")

    if args.title:
        title = args.title
    elif meta.get("title"):
        title = meta["title"]
    else:
        try:
            title = suggest_title([{"sourceText": s["text"]} for s in sentences], args.model)
        except (RuntimeError, IndexError, subprocess.TimeoutExpired) as error:
            print(f"  could not write a title ({error}), using the file name")
            title = source.stem
    meta["title"] = title
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    slug = material_slug(library, title, raw_key)
    print(f"  title: {title}")

    folder = library / "materials" / slug
    folder.mkdir(parents=True, exist_ok=True)
    is_video = original.suffix.lower() in BROWSER_VIDEO
    # Trimming makes a new audio file, so videos keep their full length and picture.
    if args.keep_all or is_video:
        media = folder / f"{slug}{original.suffix}"
        if not media.exists():
            shutil.copy2(original, media)
    else:
        ranges = keep_ranges(sentences)
        media = folder / f"{slug}.m4a"
        cut_audio(original, ranges, media)
        sentences = shift_to_trimmed(sentences, ranges)

    lesson_path = folder / "lesson.json"
    previous = json.loads(lesson_path.read_text(encoding="utf-8")) if lesson_path.exists() else {}
    duration = duration_of(media)
    print(f"  audio: {duration_of(original) / 60:.1f} min -> {duration / 60:.1f} min")
    lesson = {
        "media": {
            "type": "video" if is_video else "audio",
            "path": f"/media/{media.name}",
            "duration": round(duration, 2),
            "title": title,
        },
        "languages": {"source": "English", "target": "Chinese"},
        "raw": raw_key,
        "chunks": build_chunks(sentences, previous.get("chunks", [])),
    }

    def save() -> None:
        lesson_path.write_text(json.dumps(lesson, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    save()
    register(library, lesson, slug, media, lesson_path, recorded_at(original))

    if not args.no_translate:
        print(f"Translating with claude {args.model}...")
        translate_chunks(
            lesson["chunks"],
            model=args.model,
            batch_size=args.batch_size,
            parallel=args.parallel,
            extra=args.context,
            on_progress=save,
        )
        save()
        missing = sum(1 for c in lesson["chunks"] if not c["translation"])
        if missing:
            print(f"  {missing} sentences have no translation yet. Run the same command again to fill them.")

    print(f"Done in {time.monotonic() - started:.0f}s: {lesson_path}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("recordings", type=Path, nargs="+")
    parser.add_argument(
        "--library", type=Path, default=DEFAULT_LIBRARY,
        help=f"Working folder with registry.json and materials/. Default: LINGUA_MATE_LIBRARY or {DEFAULT_LIBRARY}.",
    )
    parser.add_argument("--title", help="Title shown in the library. Default: Claude writes one from the content.")
    parser.add_argument("--context", default="", help="Who/what the talk is about, to help translation.")
    parser.add_argument("--glossary", default="", help="Names and terms that help Whisper spell things right.")
    parser.add_argument("--whisper-model", default=DEFAULT_MODEL)
    parser.add_argument("--model", default="haiku", help="Claude model for translation. Default: haiku.")
    parser.add_argument("--batch-size", type=int, default=20)
    parser.add_argument("--parallel", type=int, default=4)
    parser.add_argument("--min-clarity", type=float, default=MIN_CLARITY, help="Drop sentences below this (0-1).")
    parser.add_argument("--keep-all", action="store_true", help="Keep unclear sentences and silences.")
    parser.add_argument("--no-translate", action="store_true", help="Only transcribe and split.")
    parser.add_argument("--retranscribe", action="store_true", help="Ignore the saved Whisper result.")
    argv = sys.argv[1:]
    if argv and argv[0] == "--":
        argv = argv[1:]
    args = parser.parse_args(argv)
    args.library = args.library.expanduser().resolve()
    if args.title and len(args.recordings) > 1:
        parser.error("--title works with one recording at a time")
    return args


def main() -> int:
    args = parse_args()
    for recording in args.recordings:
        source = recording.expanduser().resolve()
        if not source.exists():
            raise SystemExit(f"Recording not found: {source}")
        process(source, args)
    print("Open the page: pnpm dev")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
