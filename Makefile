PY := .venv/bin/python
PYTEST := $(PY) -m pytest

.PHONY: check lint type test live setup upgrade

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

# The lock is authoritative: install it first, then the package without re-resolving.
setup:
	/opt/homebrew/bin/python3.12 -m venv .venv
	.venv/bin/pip install -r requirements.lock
	.venv/bin/pip install -e . --no-deps
	$(PY) -m pip check
	git config core.hooksPath .githooks

# Refresh the lock from pyproject.toml on purpose (needs network), reinstall it into the
# venv, then run the gate.
upgrade:
	@if command -v uv >/dev/null 2>&1; then \
		uv pip compile --upgrade --extra dev pyproject.toml -o requirements.lock; \
	else \
		.venv/bin/pip install pip-tools && \
		.venv/bin/pip-compile --upgrade --extra dev pyproject.toml -o requirements.lock; \
	fi
	$(MAKE) setup
	$(MAKE) check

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

# Scheduled mode jobs (LAG-1431): print-only, like the service targets; installs nothing.
.PHONY: schedule-plists schedule-install-help

schedule-plists:  # Print one launchd calendar plist per enabled, scheduled mode.
	@$(PY) scripts/render_mode_plists.py --config config.toml
schedule-install-help:  # Print the commands that install those plists; runs none of them.
	@$(PY) scripts/render_mode_plists.py --config config.toml --install-help
