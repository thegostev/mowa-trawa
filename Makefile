PY := .venv/bin/python
PYTEST := $(PY) -m pytest

.PHONY: check lint type test live setup

# The gate before every commit. Offline only.
check: lint type test

lint:
	.venv/bin/ruff check .

type:
	.venv/bin/mypy

test:
	$(PYTEST) tests -q -m 'not live'

# Hits Ollama Cloud: needs OLLAMA_API_KEY and network.
live:
	$(PYTEST) tests -m live -v

setup:
	/opt/homebrew/bin/python3.12 -m venv .venv
	.venv/bin/pip install -e ".[dev]"
	git config core.hooksPath .githooks

# Install the committed git hooks only (no venv work).
hooks:
	git config core.hooksPath .githooks

.PHONY: hooks

# --- launchd service (LAG-261) ---------------------------------------------------
# Nothing here installs or starts the bot: these targets print the plist and the exact
# commands for a human. Installing is Alex's step (see docs/launchd-service.md).
SERVICE_LABEL := com.babciobot.bot

.PHONY: service-plist service-status service-install-help service-restart-help backup backup-plist

backup:  # One DB backup now into ~/Projects/babciobot/backups (LAG-1221).
	$(PY) scripts/backup_db.py --config config.toml

backup-plist:  # Print the daily-backup plist (redirect it into ~/Library/LaunchAgents).
	@$(PY) scripts/render_backup_plist.py

service-plist:  # Print the rendered plist (redirect it into ~/Library/LaunchAgents).
	@$(PY) scripts/render_launchd_plist.py

service-status:  # Show launchd's view of the loaded job (read-only).
	launchctl print gui/$$(id -u)/$(SERVICE_LABEL)

service-install-help:  # Print the one-time install commands; runs none of them.
	@echo "One-time install (human, after the manual bot is stopped):"
	@echo "  mkdir -p logs ~/Library/LaunchAgents"
	@echo "  $(PY) scripts/render_launchd_plist.py > ~/Library/LaunchAgents/$(SERVICE_LABEL).plist"
	@echo "  plutil -lint ~/Library/LaunchAgents/$(SERVICE_LABEL).plist"
	@echo "  launchctl bootstrap gui/$$(id -u) ~/Library/LaunchAgents/$(SERVICE_LABEL).plist"
	@echo "  make service-status"

service-restart-help:  # Print the update/restart commands; runs none of them.
	@echo "Restart after a code or config change:"
	@echo "  launchctl kickstart -k gui/$$(id -u)/$(SERVICE_LABEL)"
	@echo "  tail -f logs/babciobot.log"
	@echo "  then send /status in the Telegram group"

# --- scheduled mode jobs (LAG-1431, LAG-1220) -----------------------------------
# Print-only, like the service targets: a human writes the plists and runs launchctl.
# Nothing here installs or starts a job.
.PHONY: schedule-plists schedule-install-help

schedule-plists:  # Print one launchd calendar plist per enabled, scheduled mode.
	@$(PY) scripts/render_mode_plists.py --config config.toml

schedule-install-help:  # Print the commands that install those plists; runs none of them.
	@$(PY) scripts/render_mode_plists.py --config config.toml --install-help
