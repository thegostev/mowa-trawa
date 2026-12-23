"""Tests for babciobot.config."""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path

import pytest

from babciobot.config import (
    UNSET_CHAT_ID,
    ConfigError,
    ModeSchedule,
    ScheduleKind,
    StorageConfig,
    _load_dotenv,
    get_api_key,
    get_bot_token,
    get_gemini_key,
    get_secret,
    load_config,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
REPO_CONFIG = REPO_ROOT / "config.example.toml"


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_loads_real_config_toml():
    """The shipped config.toml must be valid and carry the two configured jobs."""
    cfg = load_config(REPO_CONFIG, load_secrets=False)
    assert cfg.llm.base_url == "https://ollama.com/v1"
    assert cfg.llm.max_retries >= 1
    # Both jobs configured with non-empty model ids (exact ids verified live in step 0,
    # not asserted here to keep the unit test offline and non-brittle).
    assert cfg.models.get("correction")
    assert cfg.models.get("grading")
    # db_path resolves to an absolute path, and never inside the synced vault.
    assert cfg.storage.db_path.is_absolute()
    assert cfg.storage.db_path.name == "babciobot.db"
    assert not cfg.storage.db_path.is_relative_to(REPO_ROOT)


def test_missing_file_raises(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "nope.toml", load_secrets=False)


def test_missing_file_points_at_the_example(tmp_path):
    """Real values live only in a local, gitignored config.toml; the error says how to make it."""
    with pytest.raises(ConfigError, match="config.example.toml"):
        load_config(tmp_path / "config.toml", load_secrets=False)


def test_real_config_is_gitignored():
    """config.toml holds names and chat ids, so git must never pick it up."""
    ignore = (REPO_ROOT / ".gitignore").read_text().splitlines()
    assert "/config.toml" in ignore


def test_bad_toml_raises(tmp_path):
    path = _write(tmp_path / "bad.toml", "this is = = not toml")
    with pytest.raises(ConfigError, match="Invalid TOML"):
        load_config(path, load_secrets=False)


def test_missing_llm_key_raises(tmp_path):
    path = _write(tmp_path / "c.toml", "[storage]\ndb_path = \"x.db\"\n")
    with pytest.raises(ConfigError, match="llm"):
        load_config(path, load_secrets=False)


def test_model_for_returns_value(tmp_config):
    assert tmp_config.model_for("correction") == "fake-model"
    assert tmp_config.model_for("grading") == "fake-grader"


def test_model_for_unknown_job_raises(tmp_config):
    with pytest.raises(ConfigError, match="No model configured"):
        tmp_config.model_for("essay-grading")


def test_storage_default_is_next_to_env():
    """StorageConfig defaults to the path outside the repo and the synced vault."""
    assert StorageConfig().db_path == Path("~/Projects/babciobot/babciobot.db")


def test_shipped_config_uses_the_default_storage_path():
    cfg = load_config(REPO_CONFIG, load_secrets=False)
    assert cfg.storage.db_path == Path("~/Projects/babciobot/babciobot.db").expanduser()


@pytest.mark.parametrize(
    "db_path",
    [
        "/Users/a/Documents/Obsidian/Vault/data/babciobot.db",
        "/Users/a/Library/Mobile Documents/iCloud~md~obsidian/Documents/Vault/b.db",
        "/Users/a/iCloud~md~obsidian/Vault/b.db",
    ],
)
def test_db_path_inside_synced_folder_raises(tmp_path, db_path):
    """SQLite WAL files must never sit in a synced notes folder (LAG-1453)."""
    path = _write(tmp_path / "c.toml", MINIMAL_LLM + f"[storage]\ndb_path='{db_path}'\n")
    with pytest.raises(ConfigError, match="synced"):
        load_config(path, load_secrets=False)


def test_relative_db_path_resolves_against_repo_root(tmp_path):
    path = _write(
        tmp_path / "c.toml",
        "[llm]\nbase_url='x'\ntimeout_seconds=1\nmax_retries=0\nretry_backoff_seconds=0.0\n"
        "[storage]\ndb_path='logs/calls.db'\n",
    )
    cfg = load_config(path, load_secrets=False)
    assert cfg.storage.db_path == path.parent / "logs" / "calls.db"


def test_tilde_db_path_expands_outside_the_repo(tmp_path):
    """The shipped default uses "~" so the SQLite file stays out of the synced vault."""
    path = _write(
        tmp_path / "c.toml",
        "[llm]\nbase_url='x'\ntimeout_seconds=1\nmax_retries=0\nretry_backoff_seconds=0.0\n"
        "[storage]\ndb_path='~/babciobot/calls.db'\n",
    )
    cfg = load_config(path, load_secrets=False)
    assert cfg.storage.db_path == Path("~/babciobot/calls.db").expanduser()


def test_load_dotenv_sets_missing_var_and_respects_existing(tmp_path, monkeypatch):
    env_file = _write(tmp_path / ".env", "# a comment\nOLLAMA_API_KEY='sk-test-123'\nOTHER=val\n")
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    monkeypatch.delenv("OTHER", raising=False)

    _load_dotenv(env_file)
    assert os.environ["OLLAMA_API_KEY"] == "sk-test-123"
    assert os.environ["OTHER"] == "val"

    # Existing env vars are not overwritten.
    monkeypatch.setenv("OTHER", "already-set")
    _load_dotenv(env_file)
    assert os.environ["OTHER"] == "already-set"


def test_get_api_key_from_env(tmp_config, monkeypatch):
    monkeypatch.setenv("OLLAMA_API_KEY", "sk-from-env")
    assert get_api_key(tmp_config) == "sk-from-env"


def test_gemini_key_from_env(tmp_config, monkeypatch):
    """An exported key wins over the Keychain, so a shell run can override it."""
    monkeypatch.setenv("GEMINI_API_KEY", "from-env")
    assert get_gemini_key(tmp_config, keychain=lambda service: "from-keychain") == "from-env"


def test_gemini_key_from_keychain(tmp_config, monkeypatch):
    """Scheduled runs have no exported key; the Keychain item is the normal path."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    seen = []

    def keychain(service: str) -> str:
        seen.append(service)
        return "from-keychain"

    assert get_gemini_key(tmp_config, keychain=keychain) == "from-keychain"
    assert seen == ["gemini-api-key"]


def test_gemini_key_missing_everywhere_raises(tmp_config, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(ConfigError, match="Keychain"):
        get_gemini_key(tmp_config, keychain=lambda service: None)


def test_get_api_key_missing_raises(tmp_config, monkeypatch):
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    # The fixture's env_path (tmp_path / ".env") does not exist, so nothing loads.
    with pytest.raises(ConfigError, match="not set"):
        get_api_key(tmp_config)

# ---------------------------------------------------------- telegram / chats / learners

MINIMAL_LLM = (
    "[llm]\nbase_url='x'\ntimeout_seconds=1\nmax_retries=0\nretry_backoff_seconds=0.0\n"
)


def test_real_config_has_telegram_chats_and_learners():
    """The shipped config.toml carries the T-06/T-07 knobs, with chat ids still unset."""
    cfg = load_config(REPO_CONFIG, load_secrets=False)
    assert cfg.telegram.token_env_var == "TELEGRAM_BOT_TOKEN"
    assert cfg.telegram.bot_username == "babciobot"
    # Chat ids ship as the unset sentinel — never fake numbers (FYR-180 fills them in).
    assert cfg.chats.group == UNSET_CHAT_ID
    assert sorted(cfg.chats.unconfigured()) == ["ania", "group", "piotr"]
    assert cfg.chats.allowed_ids() == set()
    # Learners are identity only — scheduling moved outside the bot (ADR 0001).
    assert sorted(cfg.learners) == ["ania", "piotr"]
    assert cfg.learners["ania"].display_name == "Ania"
    assert cfg.learners["piotr"].display_name == "Piotr"
    assert cfg.logs.dir.is_absolute()


def test_unset_chat_id_raises_with_actionable_message(tmp_config):
    with pytest.raises(ConfigError) as excinfo:
        tmp_config.chats.require("ania")
    message = str(excinfo.value)
    assert "not configured yet" in message
    assert "/status" in message and "config.toml" in message


def test_configured_chat_id_is_returned(configured_config):
    assert configured_config.chats.require("group") == -1001234567890
    assert configured_config.chats.require("ania") == 111111
    assert configured_config.chats.allowed_ids() == {-1001234567890, 111111, 222222}
    assert configured_config.chats.unconfigured() == []


def test_require_unknown_chat_raises(configured_config):
    with pytest.raises(ConfigError, match="Unknown chat"):
        configured_config.chats.require("babcia")


def test_learner_for_chat(configured_config):
    assert configured_config.learner_for_chat(222222).display_name == "Piotr"
    assert configured_config.learner_for_chat(-1001234567890) is None
    assert configured_config.learner_for_chat(999) is None


def test_chats_entry_without_a_learner_raises(tmp_path):
    path = _write(
        tmp_path / "c.toml",
        MINIMAL_LLM + "[chats]\ngroup = 0\npiotrr = 5\n"
        "[learners.piotr]\ndisplay_name='Piotr'\n",
    )
    with pytest.raises(ConfigError, match="no matching learner"):
        load_config(path, load_secrets=False)


def test_non_integer_chat_id_raises(tmp_path):
    path = _write(tmp_path / "c.toml", MINIMAL_LLM + "[chats]\ngroup = 'minus-one'\n")
    with pytest.raises(ConfigError, match="not an integer"):
        load_config(path, load_secrets=False)


def test_missing_learner_key_raises(tmp_path):
    path = _write(tmp_path / "c.toml", MINIMAL_LLM + "[learners.ania]\n")
    with pytest.raises(ConfigError, match="Missing \\[learners.ania\\] key"):
        load_config(path, load_secrets=False)


def test_defaults_when_new_sections_absent(tmp_path):
    """A config predating T-06 still loads — the new sections are all optional."""
    path = _write(tmp_path / "c.toml", MINIMAL_LLM)
    cfg = load_config(path, load_secrets=False)
    assert cfg.telegram.token_env_var == "TELEGRAM_BOT_TOKEN"
    assert cfg.chats.allowed_ids() == set()
    assert cfg.learners == {}
    assert cfg.groups == {}
    assert cfg.logs.dir == tmp_path / "logs"


# ---------------------------------------------------------- groups (LAG-1201)

GROUPS_TOML = (
    MINIMAL_LLM
    + "[chats]\ngroup = -100111\n"
    + "[modes.flashcards]\nenabled = true\ncount = 3\nmin_words = 2\n"
    + "[groups.ania-piotr]\nchat_id = -100222\n"
    + "[groups.ania-piotr.modes.flashcards]\ncount = 4\nenabled = false\n"
)


def test_groups_parse_chat_id_and_mode_overrides(tmp_path):
    """A group carries its own chat id and per-plugin overrides, keyed by slug."""
    cfg = load_config(_write(tmp_path / "c.toml", GROUPS_TOML), load_secrets=False)

    group = cfg.groups["ania-piotr"]
    assert group.chat_id == -100222
    assert group.modes["flashcards"].enabled is False
    assert group.modes["flashcards"].settings == {"count": 4}


def test_group_overrides_merge_over_mode_defaults(tmp_path):
    """Group settings win key by key; anything omitted falls back to [modes.<name>]."""
    cfg = load_config(_write(tmp_path / "c.toml", GROUPS_TOML), load_secrets=False)

    default = cfg.mode_config("flashcards")
    effective = cfg.for_group(cfg.groups["ania-piotr"]).mode_config("flashcards")

    assert (default.enabled, default.settings) == (True, {"count": 3, "min_words": 2})
    assert effective.enabled is False
    assert effective.settings == {"count": 4, "min_words": 2}


def test_for_group_leaves_the_shared_config_untouched(tmp_path):
    """Resolving one group must not mutate the defaults other runs read."""
    cfg = load_config(_write(tmp_path / "c.toml", GROUPS_TOML), load_secrets=False)

    cfg.for_group(cfg.groups["ania-piotr"])

    assert cfg.mode_config("flashcards").enabled is True
    assert cfg.mode_config("flashcards").settings["count"] == 3


def test_group_without_chat_id_inherits_chats_group(tmp_path):
    """One chat id in [chats] is enough until the group table carries its own."""
    path = _write(
        tmp_path / "c.toml", MINIMAL_LLM + "[chats]\ngroup = -100111\n[groups.a]\n"
    )
    cfg = load_config(path, load_secrets=False)
    assert cfg.groups["a"].chat_id == -100111


def test_resolve_group_uses_the_only_configured_group(tmp_path):
    cfg = load_config(_write(tmp_path / "c.toml", GROUPS_TOML), load_secrets=False)
    assert cfg.resolve_group(None).slug == "ania-piotr"


def test_resolve_group_requires_a_slug_when_several_exist(tmp_path):
    path = _write(
        tmp_path / "c.toml", MINIMAL_LLM + "[groups.a]\nchat_id = -1\n[groups.b]\nchat_id = -2\n"
    )
    cfg = load_config(path, load_secrets=False)

    with pytest.raises(ConfigError, match="--group"):
        cfg.resolve_group(None)
    assert cfg.resolve_group("b").chat_id == -2


def test_resolve_group_unknown_slug_lists_known_groups(tmp_path):
    cfg = load_config(_write(tmp_path / "c.toml", GROUPS_TOML), load_secrets=False)

    with pytest.raises(ConfigError, match="ania-piotr"):
        cfg.resolve_group("nope")


def test_resolve_group_without_groups_falls_back_to_chats_group(tmp_path):
    """An existing config.toml keeps running: the one group is the [chats] group."""
    path = _write(tmp_path / "c.toml", MINIMAL_LLM + "[chats]\ngroup = -100111\n")
    cfg = load_config(path, load_secrets=False)

    group = cfg.resolve_group(None)
    assert (group.slug, group.chat_id) == ("main", -100111)


def test_resolve_group_without_groups_or_chat_id_uses_the_unset_sentinel(tmp_path):
    """A dry run needs no chat id; it still resolves to a group to print."""
    cfg = load_config(_write(tmp_path / "c.toml", MINIMAL_LLM), load_secrets=False)
    assert cfg.resolve_group(None).chat_id == UNSET_CHAT_ID


def test_group_body_must_be_a_table(tmp_path):
    path = _write(tmp_path / "c.toml", MINIMAL_LLM + "[groups]\na = 5\n")
    with pytest.raises(ConfigError, match="\\[groups.a\\]"):
        load_config(path, load_secrets=False)


def test_group_mode_enabled_must_be_boolean(tmp_path):
    path = _write(
        tmp_path / "c.toml",
        MINIMAL_LLM + "[groups.a]\nchat_id = -1\n[groups.a.modes.flashcards]\nenabled = 'yes'\n",
    )
    with pytest.raises(ConfigError, match="enabled"):
        load_config(path, load_secrets=False)


def test_real_example_config_shows_one_fake_group():
    """The committed example is the shape a human copies: one group with fake values."""
    cfg = load_config(REPO_CONFIG, load_secrets=False)
    assert len(cfg.groups) == 1
    group = next(iter(cfg.groups.values()))
    assert group.slug and group.chat_id != UNSET_CHAT_ID


def test_get_bot_token_from_env(tmp_config, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:from-env")
    assert get_bot_token(tmp_config) == "123456:from-env"


def test_get_bot_token_from_dotenv(tmp_config, monkeypatch):
    """Same env -> .env -> clear error path as the LLM key, one implementation."""
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    _write(tmp_config.secrets.env_path, "TELEGRAM_BOT_TOKEN=123456:from-dotenv\n")
    assert get_bot_token(tmp_config) == "123456:from-dotenv"


def test_get_bot_token_missing_raises_with_botfather_hint(tmp_config, monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    with pytest.raises(ConfigError) as excinfo:
        get_bot_token(tmp_config)
    message = str(excinfo.value)
    assert "TELEGRAM_BOT_TOKEN not set" in message
    assert "BotFather" in message
    assert str(tmp_config.secrets.env_path) in message


def test_get_secret_honours_a_configured_env_var_name(tmp_config, monkeypatch):
    """The token env var name is itself a config knob."""
    monkeypatch.setenv("SOME_OTHER_NAME", "abc")
    assert get_secret(tmp_config, "SOME_OTHER_NAME") == "abc"


# ---------------------------------------------------------- models: default fallback

def test_model_for_falls_back_to_default(tmp_config):
    """An unnamed job uses the [models] default when one is configured."""
    cfg = dataclasses.replace(
        tmp_config, models={"default": "fallback-model", "correction": "fake-model"}
    )
    assert cfg.model_for("correction") == "fake-model"
    assert cfg.model_for("essay-grading") == "fallback-model"


def test_model_for_default_not_listed_as_job(tmp_config):
    """With no default set, the error lists real jobs and never the `default` key."""
    with pytest.raises(ConfigError) as exc:
        tmp_config.model_for("essay-grading")
    known = str(exc.value).split("Known jobs:")[1]
    assert "correction" in known and "default" not in known


def test_real_config_has_a_default(tmp_config):
    """config.toml ships a default so a new job never hard-fails on first use."""
    cfg = load_config(REPO_CONFIG, load_secrets=False)
    assert cfg.models.get("default")


# ---------------------------------------------------------- coach language (LAG-1172)

def _learner_toml(extra: str = "") -> str:
    return (
        MINIMAL_LLM
        + "[learners.ania]\ndisplay_name='Ania'\nanchor_time='07:15'\n"
        + "timezone='Europe/Warsaw'\n"
        + extra
    )


def test_coach_language_defaults_to_ukrainian(tmp_path):
    """A learner with no coach_language gets Ukrainian, the product default."""
    path = _write(tmp_path / "c.toml", _learner_toml())
    cfg = load_config(path, load_secrets=False)
    assert cfg.learners["ania"].coach_language == "uk"


def test_coach_language_accepts_every_supported_code(tmp_path):
    from babciobot.config import COACH_LANGUAGES

    assert frozenset({"uk", "pl", "en", "ru"}) == COACH_LANGUAGES
    for code in sorted(COACH_LANGUAGES):
        path = _write(tmp_path / f"{code}.toml", _learner_toml(f"coach_language='{code}'\n"))
        cfg = load_config(path, load_secrets=False)
        assert cfg.learners["ania"].coach_language == code


def test_unknown_coach_language_raises(tmp_path):
    path = _write(tmp_path / "c.toml", _learner_toml("coach_language='de'\n"))
    with pytest.raises(ConfigError, match="coach_language"):
        load_config(path, load_secrets=False)


def test_real_config_learners_speak_ukrainian_by_default():
    cfg = load_config(REPO_CONFIG, load_secrets=False)
    assert {learner.coach_language for learner in cfg.learners.values()} == {"uk"}


# ---------------------------------------------------------- exam date (LAG-1173)

def test_exam_date_absent_means_none(tmp_path):
    """A config without [exam] works exactly as before."""
    path = _write(tmp_path / "c.toml", MINIMAL_LLM)
    cfg = load_config(path, load_secrets=False)
    assert cfg.exam.date is None


def test_exam_date_empty_string_means_none(tmp_path):
    path = _write(tmp_path / "c.toml", MINIMAL_LLM + "[exam]\ndate = \"\"\n")
    cfg = load_config(path, load_secrets=False)
    assert cfg.exam.date is None


def test_exam_date_parses_strict_iso(tmp_path):
    from datetime import date

    path = _write(tmp_path / "c.toml", MINIMAL_LLM + "[exam]\ndate = \"2026-06-15\"\n")
    cfg = load_config(path, load_secrets=False)
    assert cfg.exam.date == date(2026, 6, 15)


@pytest.mark.parametrize("bad", ["22.01.2027", "2027-1-22", "20270122", "2027-13-01", "tomorrow"])
def test_exam_date_rejects_non_iso_values(tmp_path, bad):
    path = _write(tmp_path / "c.toml", MINIMAL_LLM + f"[exam]\ndate = \"{bad}\"\n")
    with pytest.raises(ConfigError, match="exam"):
        load_config(path, load_secrets=False)


def test_exam_section_must_be_a_table(tmp_path):
    path = _write(tmp_path / "c.toml", "exam = \"2027-01-22\"\n" + MINIMAL_LLM)
    with pytest.raises(ConfigError, match="\\[exam\\]"):
        load_config(path, load_secrets=False)


def test_real_config_example_leaves_exam_date_unset():
    """The example must not carry the real date; that lives only in local config.toml."""
    cfg = load_config(REPO_CONFIG, load_secrets=False)
    assert cfg.exam.date is None


def test_talk_idle_minutes_defaults_to_sixty(tmp_path):
    path = _write(tmp_path / "c.toml", MINIMAL_LLM)
    assert load_config(path, load_secrets=False).coach.talk_idle_minutes == 60


def test_talk_idle_minutes_is_read_from_the_coach_table(tmp_path):
    path = _write(tmp_path / "c.toml", MINIMAL_LLM + "[coach]\ntalk_idle_minutes = 15\n")
    assert load_config(path, load_secrets=False).coach.talk_idle_minutes == 15


@pytest.mark.parametrize("bad", ["0", "-5", "sixty", "1.5"])
def test_talk_idle_minutes_rejects_non_positive_or_non_integer(tmp_path, bad):
    path = _write(tmp_path / "c.toml", MINIMAL_LLM + f"[coach]\ntalk_idle_minutes = {bad}\n")
    with pytest.raises(ConfigError, match="talk_idle_minutes"):
        load_config(path, load_secrets=False)


def test_real_config_example_ships_the_idle_window():
    cfg = load_config(REPO_CONFIG, load_secrets=False)
    assert cfg.coach.talk_idle_minutes == 60


# --- the per-job fallback table (LAG-1199) -------------------------------------------

_BASE = (
    "[llm]\nbase_url='x'\ntimeout_seconds=1\nmax_retries=0\nretry_backoff_seconds=0.0\n"
    "[storage]\ndb_path='x.db'\n"
)


def test_fallback_table_is_parsed(tmp_path):
    """``[models.fallback]`` resolves per job, with ``default`` covering the rest."""
    path = _write(
        tmp_path / "c.toml",
        _BASE + '[models]\ndefault="a"\ncorrection="b"\n\n'
        '[models.fallback]\ndefault="z"\ncorrection="y"\n',
    )
    cfg = load_config(path, load_secrets=False)
    assert cfg.model_fallbacks == {"default": "z", "correction": "y"}
    assert cfg.fallback_model_for("correction") == "y"
    assert cfg.fallback_model_for("grading") == "z"  # unnamed jobs take the default
    # The sub-table stays out of the flat primary table.
    assert cfg.models == {"default": "a", "correction": "b"}
    assert cfg.model_for("correction") == "b"


def test_missing_fallback_table_means_no_fallback(tmp_path):
    """The pre-LAG-1199 config stays valid: no fallback, ``model_for`` unchanged."""
    path = _write(tmp_path / "c.toml", _BASE + '[models]\ndefault="a"\n')
    cfg = load_config(path, load_secrets=False)
    assert cfg.model_fallbacks == {}
    assert cfg.fallback_model_for("correction") is None


def test_non_string_fallback_value_raises(tmp_path):
    path = _write(tmp_path / "c.toml", _BASE + '[models]\ndefault="a"\n\n[models.fallback]\ndefault=3\n')
    with pytest.raises(ConfigError, match="model id string"):
        load_config(path, load_secrets=False)


def test_fallback_that_is_not_a_table_raises(tmp_path):
    path = _write(tmp_path / "c.toml", _BASE + '[models]\ndefault="a"\nfallback="gemma4:31b"\n')
    with pytest.raises(ConfigError, match="must be a table"):
        load_config(path, load_secrets=False)


# --- per-mode schedule (LAG-1430) ----------------------------------------------------


def _schedule_toml(schedule_line: str) -> str:
    return MINIMAL_LLM + f"[modes.flashcards]\nenabled = true\n{schedule_line}\n"


def test_mode_schedule_is_a_frozen_value():
    """Both forms share one typed value; nothing can change it after parsing."""
    schedule = ModeSchedule(kind=ScheduleKind.WEEKLY, weekday="mon", hour=18, minute=5)
    assert (schedule.kind, schedule.weekday, schedule.hour, schedule.minute) == (
        "weekly", "mon", 18, 5,
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        schedule.hour = 8  # type: ignore[misc]


def test_mode_without_schedule_has_none(tmp_path):
    path = _write(tmp_path / "c.toml", MINIMAL_LLM + "[modes.flashcards]\nenabled = true\n")
    assert load_config(path, load_secrets=False).mode_config("flashcards").schedule is None


def test_daily_schedule_parses_hour_and_minute(tmp_path):
    cfg = load_config(_write(tmp_path / "c.toml", _schedule_toml('schedule = "daily 07:30"')),
                      load_secrets=False)

    assert cfg.mode_config("flashcards").schedule == ModeSchedule(
        kind=ScheduleKind.DAILY, weekday=None, hour=7, minute=30
    )


def test_weekly_schedule_parses_weekday_and_time(tmp_path):
    cfg = load_config(
        _write(tmp_path / "c.toml", _schedule_toml('schedule = "weekly mon 18:05"')),
        load_secrets=False,
    )

    assert cfg.mode_config("flashcards").schedule == ModeSchedule(
        kind=ScheduleKind.WEEKLY, weekday="mon", hour=18, minute=5
    )


def test_schedule_text_ignores_case_and_extra_spaces(tmp_path):
    cfg = load_config(
        _write(tmp_path / "c.toml", _schedule_toml('schedule = "  Weekly   Sun   09:00  "')),
        load_secrets=False,
    )

    assert cfg.mode_config("flashcards").schedule == ModeSchedule(
        kind=ScheduleKind.WEEKLY, weekday="sun", hour=9, minute=0
    )


@pytest.mark.parametrize(
    "bad",
    [
        "daily 24:00",
        "daily 07:60",
        "daily 7:30",
        "daily 07:30:00",
        "daily",
        "weekly funday 07:30",
        "weekly 07:30",
        "hourly 07:30",
        "",
    ],
)
def test_bad_schedule_names_the_value(tmp_path, bad):
    path = _write(tmp_path / "c.toml", _schedule_toml(f'schedule = "{bad}"'))

    with pytest.raises(ConfigError, match="Bad schedule") as excinfo:
        load_config(path, load_secrets=False)
    assert repr(bad) in str(excinfo.value)


def test_non_string_schedule_raises(tmp_path):
    path = _write(tmp_path / "c.toml", _schedule_toml("schedule = 730"))

    with pytest.raises(ConfigError, match="Bad schedule 730"):
        load_config(path, load_secrets=False)


SCHEDULE_GROUP_TOML = (
    MINIMAL_LLM
    + '[modes.flashcards]\nenabled = true\nschedule = "daily 07:30"\n'
    + "[groups.g]\n"
    + '[groups.g.modes.flashcards]\nschedule = "weekly fri 19:45"\n'
)


def test_group_schedule_override_merges_in_for_group(tmp_path):
    cfg = load_config(_write(tmp_path / "c.toml", SCHEDULE_GROUP_TOML), load_secrets=False)

    override = cfg.groups["g"].modes["flashcards"].schedule
    assert override == ModeSchedule(
        kind=ScheduleKind.WEEKLY, weekday="fri", hour=19, minute=45
    )
    assert cfg.for_group(cfg.groups["g"]).mode_config("flashcards").schedule == override
    # The shared default is untouched by resolving the group.
    assert cfg.mode_config("flashcards").schedule.weekday is None


def test_group_override_without_schedule_keeps_the_mode_default(tmp_path):
    path = _write(
        tmp_path / "c.toml",
        MINIMAL_LLM
        + '[modes.picture]\nschedule = "daily 20:00"\n'
        + "[groups.g]\n"
        + '[groups.g.modes.picture]\nsource = "folder"\n',
    )
    cfg = load_config(path, load_secrets=False)

    effective = cfg.for_group(cfg.groups["g"]).mode_config("picture")
    assert effective.schedule == ModeSchedule(
        kind=ScheduleKind.DAILY, weekday=None, hour=20, minute=0
    )
    assert effective.settings == {"source": "folder"}


def test_group_schedule_applies_to_a_mode_with_no_shared_schedule(tmp_path):
    path = _write(
        tmp_path / "c.toml",
        MINIMAL_LLM
        + "[groups.g]\n"
        + '[groups.g.modes.picture]\nschedule = "weekly sun 11:15"\n',
    )
    cfg = load_config(path, load_secrets=False)

    assert cfg.for_group(cfg.groups["g"]).mode_config("picture").schedule == ModeSchedule(
        kind=ScheduleKind.WEEKLY, weekday="sun", hour=11, minute=15
    )


def test_schedule_is_not_left_in_settings(tmp_path):
    cfg = load_config(_write(tmp_path / "c.toml", SCHEDULE_GROUP_TOML), load_secrets=False)

    assert "schedule" not in cfg.mode_config("flashcards").settings
    assert "schedule" not in cfg.groups["g"].modes["flashcards"].settings


def test_bad_group_schedule_names_the_group_path(tmp_path):
    path = _write(
        tmp_path / "c.toml",
        MINIMAL_LLM + "[groups.g]\n" + '[groups.g.modes.picture]\nschedule = "daily 25:00"\n',
    )

    with pytest.raises(ConfigError, match=r"groups\.g\.modes\.picture") as excinfo:
        load_config(path, load_secrets=False)
    assert "25:00" in str(excinfo.value)


def test_real_config_example_shows_both_schedule_forms():
    cfg = load_config(REPO_CONFIG, load_secrets=False)
    assert cfg.mode_config("flashcards").schedule.kind is ScheduleKind.DAILY
    assert cfg.mode_config("heartbeat").schedule.kind is ScheduleKind.WEEKLY
