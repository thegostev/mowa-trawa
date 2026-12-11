# 0004 - Voice answers: Superwhisper transcription, speech numbers, a Gemini hint

Date: 2026-12-11. Status: accepted (2026-12-11, after the LAG-1200 Polish spike).

## Context

Voice is the main input (PRD 0001): learners answer oral tasks with Telegram voice notes,
max 3 minutes. The coach needs what was really said (hesitations included), facts about
pace and pauses, and, if possible, a note on pronunciation. The bot runs on an 8 GB Mac
mini shared with other audio jobs. Two sibling projects already solved parts of this
(evaluation: vault `research/06 Voice pipeline - reuse evaluation.md`; spike:
`research/07 Voice pipeline - Superwhisper path and copy plan.md`).

The first draft of this ADR chose local mlx-whisper. The spike changed that: mlx-whisper
needs ~2.4 GB of Metal memory for a 2-minute clip on this mini, while Superwhisper's cloud
models use no local RAM, and the podscribe smoke already proved the handoff at 11 s for a
10-minute clip.

## Decision

- Convert the OGG/Opus note to 16 kHz mono WAV with ffmpeg.
- **Transcript + word timestamps: Superwhisper's `Mowa` mode**, voice model Scribe,
  language Polish, AI processing off. The bot drives the GUI app through macOS `open`
  (`babciobot/speech/superwhisper.py`).
- **Speech numbers** (words/min, pauses > 1 s, filler count) are computed in code from the
  word timestamps. Facts, not model opinion.
- **Pronunciation hint: Gemini audio input**, logged in `llm_calls`, shown only as a hint
  in its own message labelled as the pronunciation coach. If it fails, the feedback goes
  out without it.
- All three go into `coach.reply()` as input. The coach still owns the answer (ADR 0002).
- One shared lock for every Superwhisper consumer: `~/.superwhisper.lock` (bot, meetings
  daemon, podscribe). The bot restores the meetings mode after each note.
- Copy the hardened handoff rules from the podscribe smoke (LAG-1056): duration match,
  write stability, `.pipeline-consumed`, and deletion of the bot's recording.
- mlx-whisper stays a documented fallback, not built.

## Spike result (2026-12-11)

| Input | Wall | `processingTime` | LLM pass | Segments |
|---|---|---|---|---|
| 30 s | 13 s (slow probe) | 1.9 s | 1.2 s | 20 |
| 2 min, AI on | 9 s | 3.6 s | 2.5 s | 118 |
| 2 min, AI off | **7 s** | 4.3 s | none | 124 |

`languageSelected=pl`, `modelName=Scribe (Cloud)`, segments are `{start, end, text}` with
sub-second precision. With AI off, `meta.json` completes with `rawResult` and no
`llmResult` (spike step 6). p50 target of 15 s for a 2-minute note is met.

Not measured: real learner speech with hesitations (the available recording is clean
speech), Nova 3, the Gemini hint, and lock wait behind a long meeting.

## Consequences

- The bot depends on a running GUI app and the user's logged-in session; the handoff is a
  global mode switch, serialised by the lock.
- The recording lands in iCloud-synced `~/Documents`; the bot deletes it immediately after
  reading. Learner audio never reaches git or the vault.
- Superwhisper generates mode keys for custom modes, so the bot resolves the mode by its
  display name (today `custom-ANID`).
- No local speech model, so no 2.4 GB RAM cost on the mini.
- Voice notes over 3 minutes get a "send it in parts" reply and are not transcribed.

## Alternatives considered

- **Local mlx-whisper**: no GUI dependency, but ~2.4 GB Metal for a 2-minute clip and
  ~15-25 s, on a mini already running meetings and recording analysis.
- **Gemini for everything**: one call, but no reliable word timestamps, so speech numbers
  would become model guesses; quota limits.
- **Superwhisper built-in analysis**: its language model sees only text, cannot judge
  pronunciation, and would bypass the coach (ADR 0002).
- **Text only**: no speaking practice, and speaking is the exam gate.
