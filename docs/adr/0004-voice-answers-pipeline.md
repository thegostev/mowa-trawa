# 0004 - Voice answers: local whisper for words and numbers, an audio model for hints

Date: 2026-12-11. Status: proposed - accept after the Polish spike below.

## Context

Voice is the main input (PRD 0001): learners answer oral tasks with Telegram voice notes,
max 3 minutes. The coach needs what was really said (hesitations included), facts about
pace and pauses, and, if possible, a note on pronunciation. The bot runs on an 8 GB Mac
mini shared with other audio jobs. Two sibling projects already solved parts of this
(evaluation: vault `research/06 Voice pipeline - reuse evaluation.md`).

## Decision

- Convert the OGG/Opus note to 16 kHz mono WAV with ffmpeg.
- **Transcript + word timestamps: local mlx-whisper large-v3-turbo.** Keeps hesitations;
  measured ~15-20 s and 2.4 GB for a 2-minute clip on the mini (English).
- **Speech numbers** (words/min, pauses > 1 s, filler count) are computed in code from the
  word timestamps.
- **Pronunciation hint: Gemini audio input**, logged in `llm_calls`, shown only as a hint.
  If it fails, the feedback goes out without it.
- All three go into `coach.reply()` as input. The coach still owns the answer (ADR 0002).
- Copy, do not import: podscribe's `Analyzer` protocol, `CommandAnalyzer`, `bucket_words()`,
  `keychain.get_secret()`, and the flock pattern from `superwhisper_client.py` as one shared
  "heavy audio" lock so two whisper jobs never load at once.
- Superwhisper stays pluggable through `CommandAnalyzer`, not the default.

## Spike before acceptance

On real Polish voice notes from both learners: whisper accuracy, are hesitations kept,
does `word_timestamps` work in the installed mlx-whisper, end-to-end time, Gemini hint
quality.

## Consequences

- New deps: mlx-whisper (Apple Silicon only), ffmpeg on the host.
- Up to ~2.4 GB RAM per transcription; serialised by the lock with other audio jobs.
- Gemini free tier (20 requests/day) may run out; the hint is optional by design.
- Voice notes over 3 minutes get a "send it in parts" reply and are not transcribed.

## Alternatives considered

- Superwhisper Custom Mode, one pass: already in use for meetings, word segments included,
  but a GUI handoff with polling, a global mode switch, and one lock shared with hour-long
  meeting jobs - a learner could wait an hour. Its built-in analysis would also bypass the
  coach.
- Gemini for everything: one call, but quota limits and no reliable word timestamps, so
  speech numbers would become model guesses.
- Text only: no speaking practice, and speaking is the exam gate.
