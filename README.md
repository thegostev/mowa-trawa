<img width="3024" height="4032" alt="mowa-trava-brukt" src="https://github.com/user-attachments/assets/814e149c-9d39-4d50-97a5-a2dd2479ca8d" />
<div align="center">

# 🌿 mowa-trawa

**Your Polish exam coach, living in Telegram.**

<!-- Status -->
![Status](https://img.shields.io/badge/status-alpha%20%C2%B7%20in%20daily%20use-orange)
![Version](https://img.shields.io/badge/version-0.0.1-blue)
![Last commit](https://img.shields.io/github/last-commit/thegostev/mowa-trawa?label=last%20commit)
![License](https://img.shields.io/badge/license-MIT-green)

<!-- Quality -->
![Tests](https://img.shields.io/badge/tests-pytest%20%C2%B7%20offline-0A9EDC?logo=pytest&logoColor=white)
![Lint](https://img.shields.io/badge/lint-ruff-D7FF64?logo=ruff&logoColor=black)
![Types](https://img.shields.io/badge/types-mypy%20checked-2A6DB2)
![Gate](https://img.shields.io/badge/pre--commit-make%20check-success)

<!-- Tech -->
![Python](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
![Telegram](https://img.shields.io/badge/python--telegram--bot-22.8-26A5E4?logo=telegram&logoColor=white)
![Ollama](https://img.shields.io/badge/LLM-Ollama%20Cloud-000000?logo=ollama&logoColor=white)
![Gemini](https://img.shields.io/badge/Gemini-images%20%2B%20audio-8E75B2?logo=googlegemini&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-WAL-003B57?logo=sqlite&logoColor=white)
![macOS](https://img.shields.io/badge/runs%20on-macOS%20%C2%B7%20launchd-000000?logo=apple&logoColor=white)
![Exam](https://img.shields.io/badge/telc-Polish%20B1%C2%B7B2-DC143C)

</div>

---

## 💡 What it is

mowa-trawa posts short telc-style drills to your Telegram group, so you practise Polish a little every day without opening a textbook. Tap one button under any drill and an AI coach checks your text or voice answer, fixes your Polish and tells you how you sound - so you walk into the telc B1·B2 exam already used to its tasks.


<img width="1409" height="1071" alt="Screenshot 2026-12-23 at 21 38 37" src="https://github.com/user-attachments/assets/55c7e4d7-4d24-4e6e-89e2-24be880ed068" />

<img width="3024" height="4032" alt="mowa-trava-brukt" src="https://github.com/user-attachments/assets/d6ddc9f8-4371-4984-a1e5-100d9d9c61b0" />

---

## ⚙️ How it works

```mermaid
flowchart LR
    S["⏰ Scheduler<br/>(Apple Shortcuts)"] -->|bin/run-mode| M["🧩 Training mode<br/>flashcards · picture · heartbeat"]
    M -->|writes the drill| L["🧠 LLM<br/>Ollama Cloud"]
    M -->|draws the scene| G["🎨 Gemini<br/>images"]
    M --> P["💬 Group post<br/>+ Work button"]
    P -->|learner taps| T["🔒 Private talk<br/>with the coach"]
    T -->|🎙️ voice note| V["Superwhisper<br/>transcript + speech numbers"]
    V --> H["🗣️ Gemini<br/>pronunciation hint"]
    T -->|✍️ text| C["🧑‍🏫 Coach reply<br/>Ollama Cloud"]
    V --> C
    H --> C
```

**The daily loop**

| Step | What happens |
| --- | --- |
| 1️⃣ **Drill lands** | A scheduler runs one mode. It builds one material, posts it to the group, and exits. |
| 2️⃣ **Tap "Заряджай"** | The Work button opens a private DM talk about that exact drill. |
| 3️⃣ **Answer** | Send text, or a voice note (up to 3 min). Voice goes through Superwhisper and gets speech numbers. |
| 4️⃣ **Get coached** | The coach corrects your Polish in your own language (Ukrainian by default) and adds a pronunciation tip. |
| 🚩 **Report bad Polish** | `/zglos <reason>` in the DM flags a wrong correction. No LLM call. |

**Training modes**

| Mode | telc task | State |
| --- | --- | --- |
| 🃏 Flashcards - Ukrainian shown, Polish under spoilers | language elements | ✅ live |
| 🖼️ Picture - a scene plus three speaking questions | oral 1 | ✅ live |
| 💓 Heartbeat - weekly "still alive" report | - | ✅ live |
| 🎤 Presentation | oral 2 | 🔜 next |
| 🗨️ Discussion | oral 3 | 📋 planned |

Under the hood: the bot uses long-polling, so there is no public IP, no webhook and no open port. All data stays in one local SQLite file.

---

## 📋 Prerequisites

| What | Why you need it | Cost |
| --- | --- | --- |
| 🍎 **Mac** (Apple Silicon, always on - e.g. a Mac mini) | Runs the bot, Superwhisper, Keychain and launchd | your hardware |
| 🐍 **Python 3.12** via [Homebrew](https://brew.sh) | The bot itself (`brew install python@3.12`) | 🆓 free |
| 🎞️ **ffmpeg** | Converts Telegram voice notes to WAV (`brew install ffmpeg`) | 🆓 free |
| 🤖 **Telegram bot token** from [@BotFather](https://t.me/BotFather) + a group | Where drills and talks happen | 🆓 free |
| 🧠 **[Ollama Cloud](https://ollama.com/pricing) API key** | Writes drills, checks them, runs the coach | 💳 paid, per token (Pro $20/mo incl. usage). Check the pricing page - the free allowance has changed in 2026 |
| 🎨 **[Gemini API](https://ai.google.dev/pricing) key** | Picture scenes + pronunciation hint | 💳 paid for images (~$0.04-0.07 per picture). The hint runs on a Flash model with a free tier. Use `source = "folder"` to skip image costs |
| 🎙️ **[Superwhisper](https://superwhisper.com) Pro** | Transcribes voice answers (cloud model, file transcription) | 💳 paid - $8.49/mo, $84.99/yr or $249.99 lifetime. The free plan has no cloud models or file transcription |

> 💡 **Cheapest start:** text-only answers + picture mode with `source = "folder"` → you only pay for Ollama Cloud.

---

## 🚀 Set it up on your machine

**1. Clone and install**

```bash
git clone https://github.com/thegostev/mowa-trawa.git
cd mowa-trawa
make setup        # .venv with Python 3.12, locked deps (requirements.lock), git hooks
```

`make setup` installs the exact versions pinned in `requirements.lock`. Later dependency
upgrades go through `make upgrade` and `make check`.

**2. Create your config**

```bash
cp config.example.toml config.toml   # gitignored - real names, chat ids, models go here
```

Every option is explained inline in [`config.example.toml`](config.example.toml).

**3. Add secrets** (kept outside the repo, `chmod 600`)

```bash
mkdir -p ~/Projects/babciobot
cp .env.example ~/Projects/babciobot/.env
chmod 600 ~/Projects/babciobot/.env
bin/set-secret TELEGRAM_BOT_TOKEN    # input is hidden
bin/set-secret OLLAMA_API_KEY

# Gemini key goes to the macOS Keychain
security add-generic-password -s gemini-api-key -a "$USER" -w
```

**4. Capture chat ids**

While every id in `[chats]` is `0`, the bot runs in bootstrap mode and answers anywhere:

```bash
.venv/bin/python scripts/run_bot.py
```

Add the bot to your group, send `/status` in the group and in each learner's DM, copy the ids into `config.toml`, then restart. From now on the bot serves only those chats.

**5. Set up voice** *(optional)*

Create a Superwhisper mode named **Mowa**: Polish, Scribe (Cloud), AI processing off. Full checklist: [`docs/superwhisper-mowa-mode.md`](docs/superwhisper-mowa-mode.md).

**6. Check and try a drill**

```bash
.venv/bin/python scripts/run_bot.py --check            # config + token + DB
bin/run-mode flashcards --group <slug> --dry-run       # builds and prints, sends nothing
bin/run-mode flashcards --group <slug>                 # real post
```

**7. Run it 24/7**

| Task | How | Guide |
| --- | --- | --- |
| Keep the bot alive (start at login, restart on crash) | launchd LaunchAgent | [`docs/launchd-service.md`](docs/launchd-service.md) |
| Post drills on a schedule | one Apple Shortcut per mode | [`docs/scheduling-modes.md`](docs/scheduling-modes.md) |
| Back up the database daily | `make backup` + launchd job | `make backup-plist` |
| Run from a clean clone outside a synced folder | `bin/install-deploy-clone --dry-run` | script header |

> ⚠️ Telegram allows one poller per token. Never run a manual copy next to the service.

---

## 🧪 Develop

```bash
make check    # ruff + mypy + offline tests - the gate before every commit
make live     # tests that call Ollama Cloud (needs a key + network)
make upgrade  # refresh requirements.lock, reinstall, then make check
```

`make setup` installs the exact versions pinned in `requirements.lock`. Dependency upgrades
go through `make upgrade` and `make check`: `make upgrade` refreshes the lock from
`pyproject.toml`, reinstalls it into `.venv`, and runs the gate.

| Read next | For |
| --- | --- |
| [`CONTEXT.md`](CONTEXT.md) | the words this project uses |
| [`AGENTS.md`](AGENTS.md) | code layout and import rules |
| [`docs/adr/`](docs/adr) · [`docs/prd/`](docs/prd) | decisions and product shape |

---

<div align="center">

MIT © thegostev · Made for learners who'd rather talk than memorise 🇵🇱

</div>
