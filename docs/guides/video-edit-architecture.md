# `video-edit` — architecture guide

This guide is for contributors and future maintainers, not end users.
End-user documentation lives in `skills/video-edit/SKILL.md`.

## Overview

`/video-edit` is a CLI skill that compiles a declarative `videoproject.yaml`
into a finished MP4. It wraps ffmpeg as the rendering engine, layers a Python
compiler for filter_complex graph generation, and a bash entrypoint for each
subcommand. The wedge is "videos are code" — a `videoproject.yaml` in your
repo is git-trackable and reproducible (same yaml in → same MP4 out).

## Data flow

```
                  ┌──────────────────────────────────────────────────┐
                  │                                                  │
videoproject.yaml │                  release.md                      │
        │         │                       │                          │
        │         │                       │ markdown_to_yaml.py      │
        │         │                       │                          │
        ▼         │                       ▼                          │
   ┌─────────┐    │                  ┌─────────┐                     │
   │validate │    │                  │ values.yaml                   │
   │ .py     │    │                  └─────────┘                     │
   └────┬────┘    │                       │ template_merge.py        │
        │         │                       ▼                          │
        │         │                  videoproject.yaml ◄─── (init.sh)
        │         │                       │                          │
        ▼         │                       ▼                          │
   ┌──────────────┴──────────────────────────────────────┐           │
   │      timeline_to_ffmpeg.py    (with --srt option)   │           │
   │      overlay_compiler.py      (drawtext fragments)  │           │
   │      tts_providers.py + tts.sh  → vo-manifest.json  │           │
   │      captions.py               → captions.srt       │           │
   └──────────────┬──────────────────────────────────────┘           │
                  │                                                  │
                  ▼                                                  │
            ┌──────────────────────────────────┐                     │
            │   ffmpeg invocation plan (JSON)  │                     │
            │   {inputs, filter_complex, maps, │                     │
            │    output_args, output_path}     │                     │
            └──────────────┬───────────────────┘                     │
                           │                                         │
                           ▼                                         │
                ┌──────────────────────┐                             │
                │   render.sh          │ → ffmpeg → output.mp4       │
                │   preview.sh         │ → ffmpeg → preview.mp4      │
                │   resume.sh          │ → re-invokes render with    │
                │                      │   VE_RESUME_JOB_ID set      │
                └──────────────────────┘                             │
                                                                     │
   audio post / standalone ops (don't go through the compiler):      │
   ├── denoise.sh / normalize.sh / duck.sh (audio post)              │
   ├── silence-trim.sh (one-shot silence removal)                    │
   ├── filler-trim.sh + asr_deepgram.py (Deepgram ASR)               │
   └── record-vo.sh (interactive mic recording)                      │
```

## Component layout

```
skills/video-edit/
├── SKILL.md                         # router + cookbook (≤300 lines)
├── schemas/
│   └── videoproject.schema.json     # JSON Schema — the canonical contract
├── python/
│   ├── validate.py                  # schema validator + YAML parser fallback
│   ├── timeline_to_ffmpeg.py        # YAML timeline → filter_complex DAG
│   ├── overlay_compiler.py          # overlay specs → drawtext/drawbox/zoompan
│   ├── markdown_to_yaml.py          # release.md sugar → canonical YAML
│   ├── template_merge.py            # values + template → videoproject.yaml
│   ├── tts_providers.py             # say / openai / elevenlabs plugins
│   ├── captions.py                  # voice_over.cues → SRT
│   └── asr_deepgram.py              # filler-word transcription
├── scripts/
│   ├── render.sh                    # full-quality render + job manifest
│   ├── preview.sh                   # 480p ultrafast proxy (auto-opens QuickTime)
│   ├── resume.sh                    # /video-edit resume <job-id>
│   ├── tts.sh                       # render all VO cues from a project
│   ├── record-vo.sh                 # interactive mic capture per cue
│   ├── filler-trim.sh               # ASR-based filler removal (Deepgram)
│   ├── doctor.sh                    # preflight check (filters, fonts, keys)
│   ├── init.sh                      # template + values → videoproject.yaml
│   ├── silence-trim.sh              # standalone silenceremove wrapper
│   ├── denoise.sh / normalize.sh / duck.sh  # audio post
│   ├── probe.sh / trim.sh / concat.sh / compress.sh / to-gif.sh  # original primitives
│   └── lib/common.sh                # shared helpers (cache dirs, mode signifier)
├── templates/
│   ├── release-announcement.yaml    # 60s release demo template
│   ├── walkthrough.yaml             # 90–120s tutorial template
│   ├── demo.yaml                    # 30s social square template
│   └── _questions/                  # wizard question manifests per template
└── tests/
    ├── run-tests.sh                 # 79 tests — shellcheck, schema, render
    └── fixtures/                    # YAML + sample-release.md fixtures
```

## Key design decisions

### Decision: ffmpeg `filter_complex` over multi-pass piping

**Why:** A single ffmpeg invocation guarantees A/V are processed against the
same clock. Multi-pass introduces drift between passes — even sub-frame drift
becomes audible in spoken-word VO over screen content.

**Rejected:** Per-clip pre-rendering then concat. Considered for the resume
protocol (resume from segment N). Single-pass + cached final output won out
because the actual user value is fast first-render, not partial-render
recovery — and the v1b implementation caches TTS (the expensive part)
already.

**Trade-offs:** Filter graphs become large fast (multi-clip + multi-overlay
projects can produce 1500+ char filter strings). Hard to debug.

### Decision: Python compiler + bash driver

**Why:** Hand-writing filter_complex strings beyond ~5 nodes is unmaintainable
in pure bash. Python's f-strings + readable conditionals win. Bash stays as
the entrypoint because shellcheck-clean wrappers are CI-mandatory and shell is
the natural fit for ffmpeg invocation, file I/O, exit codes.

**Rejected:** Pure Python (would mean Python wraps the ffmpeg call too —
breaks the toolkit's bash-first convention; would also mean the maintainer
can't compose with bash pipelines as easily).

**Trade-offs:** Two languages to maintain. The boundary is "Python emits
strings; bash does I/O" and we've tried hard to keep it that strict.

### Decision: `videoproject.yaml` is canonical; markdown is sugar

**Why:** Reproducibility ("same yaml → same video") is the wedge. Multiple
input formats would dilute the contract. Markdown is a thin parser that
emits the canonical YAML; the YAML is what the rest of the pipeline sees.

**Rejected:** Multiple equal-status input formats (yaml, markdown, JSON,
TOML). Breaks the canonical-artifact promise.

**Trade-offs:** Markdown sugar's expressiveness is bounded. Anything
markdown can't say must be set in YAML. Acceptable.

### Decision: TTS plugins as Python functions, not shell-out scripts

**Why:** Each provider has different auth (env var format, header format),
response format (binary vs base64), and post-processing (mp3→wav transcode).
A function-per-provider with a uniform `synth(voice, text, out_path)`
signature is cleanest.

**Trade-offs:** Adding a new TTS provider requires Python edits, not just a
shell script. Acceptable — TTS providers are stable.

### Decision: No Pillow dependency

**Why:** `from PIL import Image` is not in stdlib. Adding it as a hard dep
breaks the "ffmpeg + python3 stdlib only" promise that makes installation
trivial. Procedural drawbox approximation for arrows is uglier but works.

**Rejected:** Shipping pre-rendered PNG assets (binary files in a git repo
that's mostly text). Toolkit conventions prefer text-only.

**Trade-offs:** Arrow overlays look like rectangles instead of arrowheads.
Cursor zoom uses zoompan (built-in) instead of animated PNG sequences.

### Decision: doctor warns on v1b features but doesn't fail

**Why:** Mac users on Homebrew default ffmpeg lack `libfreetype` (drawtext)
and `libass` (subtitles). Failing doctor would block 80% of macOS first-run
users from rendering anything. Instead: doctor warns; render preflights and
refuses overlay-bearing projects upfront with an actionable hint.

**Trade-offs:** Two layers of error handling (doctor at install, render at
runtime). Acceptable because the error messages are different — doctor says
"warning, install libfreetype if you'll use overlays"; render says "your
project requires drawtext, install it now."

## Gotchas

### `filter_complex` stream re-use requires `asplit`

If a labeled output is consumed by two filters, ffmpeg silently auto-routes
the raw input source to satisfy the second consumer. Symptom: A/V duration
mismatch where the audio runs to the input file's full length (e.g., 30s
audio for a 13s timeline). See incident
`.claude/qa-knowledge/incidents/2026-05-06-video-edit-av-desync.md`.

### `sidechaincompress` output length

The output stream length matches the *sidechain control* signal, NOT the
*primary* input. For a 0.4s VO over a 10s source, sidechaincompress emits
0.4s. Workaround: `apad=whole_dur=<timeline_dur>` the VO with silence so
both inputs are equal length.

### `amix=duration=longest` vs `=first`

`longest` extends to the longer of the inputs. Combined with the previous
two gotchas, this can blow output length up to the source-file duration.
Use `duration=first` to anchor output to the primary (ducked source).

### `[0:a?]` re-use across atrim filters

Different from the asplit gotcha — multiple atrims on the same labeled
input ARE legal in ffmpeg (each atrim consumes from the original input
stream independently). This was confusing to debug because adjacent uses
of `[0:a?]` look like the same kind of fan-out. They're not.

### atrim + asetpts + concat

The minimum-correct sequence for a sub-trim is
`atrim=start=X:duration=Y,asetpts=PTS-STARTPTS`. Skipping `asetpts` produces
gaps in the concat output (timestamps from the original input persist).

### atempo speed range

`atempo` accepts 0.5–2.0 per stage. For 4× speed, chain `atempo=2.0,atempo=2.0`.
For 0.25× speed, chain `atempo=0.5,atempo=0.5`. The compiler does this
automatically; manual ffmpeg work needs to remember.

### macOS `say` AIFF → WAV transcode

`say` outputs AIFF only. The TTS provider transcodes to WAV (16-bit PCM,
48kHz mono) for pipeline consistency with OpenAI/ElevenLabs. The transcode
is not visible to callers — it just works.

### Drawtext font path resolution

`drawtext` requires an absolute path to the font file via `fontfile=`.
`font=Inter` (no path) silently picks something or errors. The overlay
compiler resolves system fonts via filesystem search + `fc-match` fallback
on Linux.

## Extension points

- **New TTS provider:** add a function to `tts_providers.PROVIDERS` with
  signature `(voice, text, out_path) -> None`. Update `estimate_cost()`.
  Update `voice_over.provider` enum in the JSON Schema.
- **New overlay type:** add a branch in `overlay_compiler.compile_overlay()`
  emitting a filter chain fragment. Add the type to the JSON Schema's
  `overlays.<key>.type` enum. Add safe-zone math if the new type has
  positioning constraints.
- **New template:** drop a YAML in `templates/<name>.yaml` with `{{key}}`
  placeholders. Add a question manifest at `templates/_questions/<name>.yaml`.
  The wizard auto-discovers it via `init.sh --list`.
- **New subcommand:** add a row to the SKILL.md "Subcommands" table. Add a
  bash script to `scripts/<name>.sh` following the existing pattern (source
  `lib/common.sh`, ve_emit_mode early, ve_require deps).
- **New ASR provider** (alternative to Deepgram): implement the same
  `transcribe(audio_path) -> dict` contract that `asr_deepgram.py` exposes.
  Add a provider arg to `filler-trim.sh`.

## Test architecture

`tests/run-tests.sh` covers:
- bash syntax + shellcheck on all scripts
- python module imports
- schema validation on every YAML fixture (skip `*-values.yaml`)
- timeline compiler determinism + structural assertions (sidechaincompress
  in graph for VO, concat=n=N for N clips, silenceremove on auto_trim)
- markdown→yaml round-trip
- overlay compiler all 8 types compile
- TTS provider registration + cost estimates
- caption SRT generation with timecodes + cue text
- caption-aware compile (vcap map + subtitles= filter)
- template merge end-to-end (template + values → schema-valid yaml)
- resume protocol wiring in render.sh
- mic-record format detection + interactive vs non-TTY split
- Deepgram filler_ranges threshold + adjacent merge
- spotlight + zoom overlay compilation
- wizard end-to-end (values + template → schema-valid yaml; vo_provider
  substituted)
- 7 bug-specific regression tests (preview.sh, ve_summarize, render.sh
  preflight, asr_deepgram error wrapping, record-vo arg parsing, template
  vo_provider, A/V sync drift)
- golden-file integration render: hermetic 5s testsrc → render → ffprobe
  duration + stream count + A/V drift < 200ms

What the suite would miss (and how a contributor would catch it):
- **Real-world video files.** The hermetic testsrc is too synthetic to
  expose A/V desync from VO mixing — that's how Bug 7 escaped CI. Mitigation:
  manual dogfooding against ~/Downloads on every release.
- **Cross-machine font resolution.** Inter availability differs by Mac.
  Mitigation: doctor warnings + Helvetica fallback chain.
- **TTS provider rate limits.** Live API tests would burn quota. Mocked
  responses (DeepgramError handling test in run-tests.sh) cover error paths
  but not happy-path latency.

## Dependencies

- **ffmpeg ≥ 6.** Required filters: `scale`, `fade`, `concat`, `amix`, `afade`,
  `atempo`, `silenceremove`, `sidechaincompress`, `afftdn`, `loudnorm`,
  `aresample`. Recommended: `drawtext` (libfreetype, for overlays), `subtitles`
  (libass, for captions). doctor.sh splits required vs recommended.
- **python3 ≥ 3.9.** All modules use `from __future__ import annotations` so
  `dict | None`-style hints don't break on 3.9.
- **shasum, du, awk, sed, grep** — standard Unix tools.
- **Optional Python:** PyYAML (validate.py falls back to a minimal parser),
  jsonschema (validate.py falls back to handwritten validator).
- **Optional CLIs:** ffplay (for record-vo playback), shellcheck (CI lint).
- **Optional auth:** OPENAI_API_KEY, ELEVENLABS_API_KEY, DEEPGRAM_API_KEY in
  `~/.config/video-edit/keys.env`. Skill runs without them — `say` is the
  fallback TTS, filler-trim is opt-in.

## Promotion readiness

For `/register --promote`:

- [ ] Multi-VO mix replaces the `vo_used[0]` single-cue limitation
- [ ] Doctor passes on M1, M2, M3 + one Linux (Ubuntu LTS)
- [ ] Maintainer ships 8 weekly release videos with the skill (8 consecutive
      Saturdays). Each `videoproject.yaml` committed alongside its MP4.
- [ ] ≥ 5 external GitHub issues requesting the skill or reporting it via
      autocomplete
- [ ] All P1 incidents in `.claude/qa-knowledge/incidents/` closed
      (currently: `2026-05-06-video-edit-av-desync.md` — closed)
- [ ] Customer SKILL.md description softened from dev-flavored language

When all met: run `/register skills/video-edit --promote`. Internal docs
(this guide + the release note + incident) stay in place — they don't
conflict with customer surface.
