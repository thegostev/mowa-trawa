# Pictures for the picture mode (telc oral 1)

Used when `[modes.picture] source = "folder"` in `config.toml`.

## How to add a picture

Put two files with the same name here:

- `03-market.jpg` - the picture (`.jpg`, `.jpeg`, `.png` or `.webp`, max 10 MB)
- `03-market.txt` - an English description of the scene: people, place, what they do, visible details

The `.txt` is the answer key. The coach compares the learner's answer with it, so write
what a good answer should mention. A picture without a `.txt` is skipped.

## How pictures are picked

- In file-name order, so a number prefix (`01-`, `02-`) sets the order.
- Each picture is used once per group. The bot marks it used when it stores the material.
- A send that failed does not count as used.
- A dry run (`bin/run-mode picture --dry-run`) shows the pick but marks nothing.
- When a group has used every picture, the run stops with exit 1 and a message. Add more pictures.

Do not rename a used picture: the new name counts as a new, unused picture.

## Privacy

This folder sits in a synced vault and the repo is public. Only add pictures you may
share, and keep personal photos out of git.
