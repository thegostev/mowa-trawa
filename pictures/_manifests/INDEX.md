# Picture deck index — batch 1

Built for Part 1A picture description (Polish B1 oral exam), partner A/B pairs.
Every picture has a same-name `.txt` answer key (required by picture mode).

## Status

- **30 photos saved = 15 of 30 planned topics** (the run was stopped mid-way).
- All finals: **1920×1280 JPEG, quality 83, under 2 MB**, md5-unique, center-crop checked.
- Source: **Pexels License** (free for commercial/non-commercial use; attribution optional).
- Topics 01–03, 07–09, 10–12: author/license/page recorded in `agent-1.md`, `agent-3.md`, `agent-4.md`.
- Topics 04–06, 25–27: saved by workers stopped before their manifests were written.
  The photos are stock-style and consistent with the rest of the batch, but **source and
  license are unverified** — replace them if auditable attribution is required.

## Pairs

| topic | files | A | B |
|---|---|---|---|
| 01 cooking-together | 01-*-a/b.jpg | family breakfast, white kitchen | family baking with aprons |
| 02 teamwork-office | 02-*-a/b.jpg | 4 colleagues at skylit table | 3 colleagues by glass wall |
| 03 shopping | 03-*-a/b.jpg | market vendor bagging fruit | couple in supermarket aisle |
| 04 train-station | 04-*-a/b.jpg | crowded platform, red train (has readable signs) | two backpackers by a train |
| 05 beach-holiday | 05-*-a/b.jpg | couple walking hand in hand | family building a sandcastle |
| 06 family-dinner | 06-*-a/b.jpg | big family meal, ~6 people | woman serving cake to a girl |
| 07 sport-fitness | 07-*-a/b.jpg | gym class, jumping jacks | couple jogging in winter park |
| 08 studying | 08-*-a/b.jpg | two students in a library | couple studying at kitchen counter |
| 09 moving-house | 09-*-a/b.jpg | couple carrying boxes into empty flat | couple lifting wrapped sofa |
| 10 picnic-park | 10-*-a/b.jpg | friends on a blanket, summer | family picnic on plaid blanket |
| 11 gardening | 11-*-a/b.jpg | couple planting seedlings, spring | woman watering rows, man guiding |
| 12 cafe-friends | 12-*-a/b.jpg | friends on café terrace, winter | two women in indoor café |
| 25 cycling | 25-*-a/b.jpg | teens resting on a bench with bikes | three road cyclists on country road |
| 26 dog-walk | 26-*-a/b.jpg | woman + girl walking a brown dog | two women walking a pack of dogs |
| 27 painting | 27-*-a/b.jpg | two people painting at a table | student painting, teacher watching |

## Not found (topics not started/finished)

13 repair, 14 doctor, 15 football, 16 concert, 17 baking, 18 kids-play, 19 remote-work,
20 winter-day, 21 cleaning, 22 workshop, 23 library, 24 bbq, 28 dance, 29 crafts, 30 museum.
(15 topics = 30 photos missing.)

## Quality flags

- `04-train-station-a.jpg` — readable text on the train and station signs; large crowd. Weakest fit to the "no text / 2–4 people" rule.
- `25-cycling-a.jpg` — brand text on the blue football jersey.
- `27-painting-b.jpg` — decorative letters ("MUS…") partially visible on the studio shelf.
- `06-family-dinner-a.jpg` — about six people, above the 2–4 guideline.
- `05-beach-holiday-a.jpg` — subjects seen from behind; no facial expressions.

## Processing recipe (for future batches)

Source ≥1920×1280 (Pexels CDN `w=2400`) → sips: normalize to JPEG → resample max 2400 →
center crop `-c 1280 1920` → JPEG q83. Telegram: send as photo (fits 2560px limit);
1920×1280 is the "good/default" size from the deck spec.
