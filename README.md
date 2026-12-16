# Lingua Mate

Intro video: https://www.bilibili.com/video/BV1yTRzBpEPk

Lingua Mate is a Codex skill package that turns an English video or podcast into a local language-learning web page. It creates transcript chunks, Chinese translations, connected-speech notes, and vocabulary notes, then shows them in a local Vite learner app.

Current input support:

- Local video or audio files
- Bilibili video URLs, only concrete `https://www.bilibili.com/video/BV...` or `/video/av...` links
- YouTube video URLs, only concrete watch, `youtu.be`, Shorts, embed, or live video links
- Spotify podcast episode URLs, only concrete `https://open.spotify.com/episode/...` links. The episode is downloaded from the show's public RSS feed, so Spotify-only shows are not supported
- Your own meeting or small-talk recordings, through the meeting pipeline (see [Meeting Recordings](#meeting-recordings))

## Recommended Workflow

The most important setup step is to create a separate folder for your learning material. Do not put your videos, generated JSON, or temporary files directly inside this skill project.

For example:

```text
lingua-mate-materials/
  registry.json
  materials/
    my-video/
      my-video.mp4
      chunks.json
      lesson.draft.json
      lesson.json
```

Each video or podcast should get its own folder under `materials/`. Keep the original media file and the generated `lesson.json` together so it is easy to rerun, validate, or add the lesson to the local app later.

## Use It With Codex

The easiest way to use Lingua Mate is to ask Codex to use the `lingua-mate` skill.

For a local file:

```text
Use the lingua-mate skill. I want to learn this local file:
/absolute/path/to/lingua-mate-materials/materials/my-video/my-video.mp4
My English level is intermediate.
```

For a Bilibili video:

```text
Use the lingua-mate skill. I want to learn this Bilibili video:
https://www.bilibili.com/video/BV...
My English level is B1.
Put the material in /absolute/path/to/lingua-mate-materials.
```

For a YouTube video:

```text
Use the lingua-mate skill. I want to learn this YouTube video:
https://www.youtube.com/watch?v=...
My English level is B1.
Put the material in /absolute/path/to/lingua-mate-materials.
```

For a Spotify podcast episode:

```text
Use the lingua-mate skill. I want to learn this Spotify episode:
https://open.spotify.com/episode/...
My English level is B1.
Put the material in /absolute/path/to/lingua-mate-materials.
```

Codex will usually:

1. Check whether the source is a local file, a supported Bilibili video link, a supported YouTube video link, or a Spotify episode link.
2. Ask for your English level if you did not provide it.
3. Download the Bilibili or YouTube video, or the Spotify episode audio, when needed.
4. Extract audio and transcribe it locally with Whisper.
5. Split the transcript into study chunks.
6. Generate Chinese translations, read-through listening notes, and vocabulary notes.
7. Validate the finished `lesson.json`.
8. Link the lesson into the local Vite app so you can study it in the browser.

Supported level descriptions include `beginner`, `intermediate`, `advanced`, CEFR levels such as `A2`, `B1`, `B2`, `C1`, or a short description like `IELTS 6.5`.

## Meeting Recordings

Use this for work meetings and small talk you recorded and couldn't fully follow. It is faster and more automatic than the normal flow:

1. Transcribe with mlx-whisper (`whisper-large-v3-turbo`) on the Apple GPU. A 33 min recording takes about 80 s.
2. Split by sentence using Whisper's word timestamps.
3. Drop sentences Whisper wasn't sure about (mumbled, noisy, far from the mic), and cut them and long silences out of the audio.
4. Name the lesson after what was said: Claude reads the transcript and writes a short title.
5. Translate with `claude -p` (Haiku by default), 20 sentences per call, 4 calls at a time.
6. Add it to the same Library as your other materials.

```bash
uv sync
pnpm replay ~/Downloads/meeting.m4a ~/Downloads/chat.m4a   # one or more
pnpm dev
```

It uses the working folder from `LINGUA_MATE_LIBRARY` (default `/Users/daniel/tools/test-lingua-mate`), or pass `--library`. Recordings are kept under `raw/<file-name>/` with the Whisper result, so reruns are fast.

| Option | Meaning |
| --- | --- |
| `--title "..."` | Your own title. Without it, Claude writes one from what was said |
| `--context "..."` | Who is talking and about what. Helps the translation, e.g. `"Sydney team standup, SCP is our product"` |
| `--glossary "..."` | Names and terms that help Whisper spell them right, e.g. `"Colin, Lily, SCP, Jira"` |
| `--model sonnet` | Better translation, slower |
| `--min-clarity 0.4` | Drop sentences below this confidence (0-1). Lower keeps more |
| `--keep-all` | Keep everything: no dropped sentences, no cut silences |
| `--no-translate` | Only transcribe and split |
| `--retranscribe` | Run Whisper again instead of using the saved result |

If some batches fail, run the same command again. It keeps the saved Whisper result and finished translations, and only fills what's missing.

## Library Page

- Each item shows its progress (not started, percent played, finished) and, for recordings, when it was recorded.
- The trash button next to an item deletes its material folder, media and registry entry (dev server only).
- In settings, turn on "Show a download button for each sentence's clip" to save one sentence as an MP3 (dev server only, needs `ffmpeg`).

## Requirements

Install these before asking Codex to process media:

- Python 3
- FFmpeg and FFprobe
- A local Whisper CLI on `PATH`: `mlx_whisper` (preferred, fast on Apple Silicon; `uv tool install mlx-whisper --python 3.12`) or `whisper` (openai-whisper, CPU fallback)
- Node.js and pnpm
- Codex CLI
- For meeting recordings: an Apple Silicon Mac, [uv](https://docs.astral.sh/uv/), and the `claude` CLI

For private or higher-quality Bilibili videos, you may also need a Bilibili `SESSDATA` value. You can pass it in the request or set it in your shell:

```bash
export BILIBILI_SESSDATA="..."
```

YouTube downloads use the reference `youtube-dl` checkout at `/Users/daniel/Workspace/youtube-dl` by default. To use a different checkout, set `YOUTUBE_DL_ROOT` or pass `--youtube-dl-root`. For videos that need browser cookies, export a Netscape cookies file path:

```bash
export YOUTUBE_COOKIES="/absolute/path/to/cookies.txt"
```

Spotify episodes need no login. The downloader reads the episode and show names from Spotify, finds the show's RSS feed through Apple Podcasts search, and downloads the same episode from that feed. If it can't find the feed, pass it yourself:

```bash
pnpm spotify -- "https://open.spotify.com/episode/..." --output-root /absolute/path/to/materials --feed "https://example.com/feed.xml"
```

Only process media that you have permission to use.

## Generated Files

Generated content is intentionally kept out of source control. A finished material folder should normally keep:

- The original media file
- `chunks.json`
- `lesson.json`

Temporary files such as extracted audio, Whisper scratch files, `ai_batches/`, `ai_filled/`, Bilibili `.m4s` fragments, youtube-dl partial files, and Spotify `.part` files can be removed after the final `lesson.json` is validated and linked.

The reusable source code for this skill lives in:

- `SKILL.md`
- `scripts/` (the meeting pipeline is in `scripts/meeting/`)
- `assets/vite-template/`
- `tests/`

## Development

Run tests:

```bash
pnpm test
```

Build the learner app:

```bash
pnpm build
```
