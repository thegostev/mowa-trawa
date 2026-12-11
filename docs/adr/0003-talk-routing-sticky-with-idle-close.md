# 0003 - Talk routing: sticky, lazy idle close, ask on return

Date: 2026-12-11. Status: accepted.

## Context

Group posts keep arriving while a learner is mid-conversation in the DM. When a plain DM
arrives, the bot must pick a talk: the one she was in, the one for the newest material, or
none yet. The old design fell back to "latest material", which attached a message to a
material she never chose.

## Decision

- Each group post carries a Work button (Заряджай). Tapping it opens a talk for that
  material with no questions asked.
- A learner has at most one open talk. Tapping the Work button on another material closes
  the current talk and opens one for the new material.
- A talk is sticky: plain DMs go to the open talk, and a new group post does not move it.
- A talk closes after `[coach] talk_idle_minutes` (60) with no messages. The close is
  lazy: nothing happens at the mark; on her next message the bot sees the talk is stale
  and closes it then. The bot never sends on its own.
- No "latest material" fallback. A message is never attached to a material she did not
  pick.
- Tapping the Work button on an old material again reopens the same talk with its full
  history (`closed_at` cleared). `open_talk()` reuses the newest talk for the
  learner/material pair, closed or open.
- A plain DM with no open talk and a previous material talk gets "Ask on return": two
  buttons, "Продовжити: <material>" and "Поговорити з тренером"; her message waits and is
  answered in the chosen path. With no previous talk it goes straight to free chat.
- Free chat is a talk with `material_id` NULL: same persona, same turns, no material.

## Consequences

- Routing is trivial: one open talk per learner, or none.
- The schema gains a nullable `material_id` (bump `SCHEMA_VERSION`) and uses `closed_at`
  for both the lazy close and the reopen.
- No in-bot timers, consistent with ADR 0001: nothing runs at the 60-minute mark.
- A swipe-reply that reopens the talk of an old bot message needs `talk_id` stored per
  outgoing message; that is a separate, later issue.

## Alternatives considered

- Latest-wins: a new group post steals the talk, so her drill lands in the wrong material.
- Newest-event-wins: mixes group posts and DM turns; hard to explain and to test.
- Ask on every switch: a Work button tap is already a clear answer; asking again is noise.
- An in-bot timer that closes talks: the bot would need a scheduler it deliberately does
  not have (ADR 0001).
