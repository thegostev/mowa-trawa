"""Tests for the picture mode's folder source: pick a stored picture, never twice per group."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest

from babciobot.config import ConfigError, ModeConfig
from babciobot.db import connect, init_db, utc_now_iso
from babciobot.materials import MaterialsRepository
from babciobot.modes.base import ModeContext, SystemClock
from babciobot.modes.picture import PictureMode, PictureSettings
from babciobot.modes.picture.folder import (
    MAX_PHOTO_BYTES,
    PictureFolderError,
    used_key,
)
from babciobot.modes.picture.mode import QUESTIONS

REPO_ROOT = Path(__file__).resolve().parents[3]


def _boom(config: Any) -> Any:
    """A factory that must never run in folder mode."""
    raise AssertionError("folder mode must not build an LLM or image client")


def folder_mode() -> PictureMode:
    """A picture mode whose LLM and image factories fail if touched."""
    return PictureMode(llm_factory=_boom, image_factory=_boom)


def add_picture(folder: Path, name: str, description: str | None = "A kitchen scene.") -> None:
    """Write one fake image and, unless None, its same-name .txt description."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(f"bytes-of-{name}".encode())
    if description is not None:
        (folder / name).with_suffix(".txt").write_text(description, encoding="utf-8")


def folder_config(tmp_config: Any, **settings: Any) -> Any:
    """A config with source = "folder", no picture_scene model, and the given knobs."""
    knobs = {"source": "folder", **settings}
    return dataclasses.replace(
        tmp_config, models={}, modes={"picture": ModeConfig(settings=knobs)}
    )


def make_ctx(config: Any, *, group_slug: str = "ania-piotr", dry_run: bool = False) -> ModeContext:
    """Build the mode context for one group."""
    return ModeContext(
        config=config,
        clock=SystemClock(),
        repo_root=REPO_ROOT,
        dry_run=dry_run,
        group_slug=group_slug,
    )


def mark_used(config: Any, group_slug: str, *names: str, status: str = "posted") -> None:
    """Store a picture material for each name, as a real run would."""
    init_db(config.storage.db_path)
    conn = connect(config.storage.db_path)
    try:
        repo = MaterialsRepository(conn)
        for name in names:
            stored = repo.create(
                mode="picture",
                group_slug=group_slug,
                content_json=json.dumps({"text": "x", "elements": [used_key(name)]}),
                now_iso=utc_now_iso(),
            )
            if status == "failed":
                repo.mark_failed(stored.id)
    finally:
        conn.close()


# ------------------------------------------------------------------ settings


def test_source_defaults_to_generated(tmp_config: Any) -> None:
    """Existing configs keep generating pictures."""
    config = dataclasses.replace(
        tmp_config, models={"picture_scene": "m"}, modes={"picture": ModeConfig()}
    )
    assert PictureSettings.from_config(config).source == "generated"


def test_folder_defaults_to_pictures_in_the_repo(tmp_config: Any) -> None:
    """Without a folder knob the pictures live in <repo>/pictures."""
    settings = PictureSettings.from_config(folder_config(tmp_config))
    assert settings.folder == tmp_config.repo_root / "pictures"


def test_relative_folder_resolves_against_the_repo(tmp_config: Any) -> None:
    """A relative folder knob is read from the repo root, like the other paths."""
    settings = PictureSettings.from_config(folder_config(tmp_config, folder="art/oral1"))
    assert settings.folder == tmp_config.repo_root / "art" / "oral1"


def test_unknown_source_is_a_config_error(tmp_config: Any) -> None:
    """A typo in the toggle fails loudly and names the two valid values."""
    with pytest.raises(ConfigError, match="generated.*folder"):
        PictureSettings.from_config(folder_config(tmp_config, source="folders"))


def test_folder_source_needs_no_scene_model(tmp_config: Any) -> None:
    """No LLM runs in folder mode, so a missing picture_scene model is fine."""
    assert PictureSettings.from_config(folder_config(tmp_config)).source == "folder"


# --------------------------------------------------------------------- build


def test_build_picks_a_picture_without_llm_or_image_calls(tmp_config: Any) -> None:
    """The first unused picture (by file name) is posted with its description as key."""
    folder = tmp_config.repo_root / "pictures"
    add_picture(folder, "02-park.jpg", "Two people walk a dog in a park.")
    add_picture(folder, "01-kitchen.png", "A family cooks dinner in a kitchen.")

    material = folder_mode().build(make_ctx(folder_config(tmp_config)))

    assert material.photo == b"bytes-of-01-kitchen.png"
    assert material.answer_key == "A family cooks dinner in a kitchen."
    assert material.elements == (used_key("01-kitchen.png"),)
    assert all(question in material.text for question in QUESTIONS)


def test_build_skips_pictures_this_group_already_used(tmp_config: Any) -> None:
    """A picture is used once per group: the next run gets the next picture."""
    config = folder_config(tmp_config)
    folder = tmp_config.repo_root / "pictures"
    add_picture(folder, "a.jpg")
    add_picture(folder, "b.jpg")
    mark_used(config, "ania-piotr", "a.jpg")

    material = folder_mode().build(make_ctx(config))

    assert material.elements == (used_key("b.jpg"),)


def test_another_group_may_still_get_the_same_picture(tmp_config: Any) -> None:
    """Used is tracked per group (chat), not across all groups."""
    config = folder_config(tmp_config)
    add_picture(tmp_config.repo_root / "pictures", "a.jpg")
    mark_used(config, "other-group", "a.jpg")

    material = folder_mode().build(make_ctx(config, group_slug="ania-piotr"))

    assert material.elements == (used_key("a.jpg"),)


def test_a_failed_send_does_not_burn_the_picture(tmp_config: Any) -> None:
    """A material marked failed never reached the group, so its picture stays unused."""
    config = folder_config(tmp_config)
    add_picture(tmp_config.repo_root / "pictures", "a.jpg")
    mark_used(config, "ania-piotr", "a.jpg", status="failed")

    material = folder_mode().build(make_ctx(config))

    assert material.elements == (used_key("a.jpg"),)


def test_pictures_without_a_description_are_skipped(tmp_config: Any) -> None:
    """The .txt is the coach's answer key; a picture without one is never posted."""
    folder = tmp_config.repo_root / "pictures"
    add_picture(folder, "a.jpg", description=None)
    add_picture(folder, "b.jpg", description="   ")
    add_picture(folder, "c.jpg")

    material = folder_mode().build(make_ctx(folder_config(tmp_config)))

    assert material.elements == (used_key("c.jpg"),)


def test_non_image_files_are_ignored(tmp_config: Any) -> None:
    """README.md and stray files in the folder are not pictures."""
    folder = tmp_config.repo_root / "pictures"
    folder.mkdir(parents=True)
    (folder / "README.md").write_text("how to add pictures", encoding="utf-8")
    add_picture(folder, "z.webp")

    material = folder_mode().build(make_ctx(folder_config(tmp_config)))

    assert material.elements == (used_key("z.webp"),)


def test_too_large_pictures_are_skipped(tmp_config: Any) -> None:
    """Telegram refuses photos over 10 MB; such a file would burn a run."""
    folder = tmp_config.repo_root / "pictures"
    add_picture(folder, "a.jpg")
    (folder / "a.jpg").write_bytes(b"x" * (MAX_PHOTO_BYTES + 1))
    add_picture(folder, "b.jpg")

    material = folder_mode().build(make_ctx(folder_config(tmp_config)))

    assert material.elements == (used_key("b.jpg"),)


def test_all_pictures_used_fails_loudly(tmp_config: Any) -> None:
    """No silent repeat: an empty pool is the runner's exit-1 path, with the fix."""
    config = folder_config(tmp_config)
    add_picture(tmp_config.repo_root / "pictures", "a.jpg")
    mark_used(config, "ania-piotr", "a.jpg")

    with pytest.raises(PictureFolderError, match="No unused picture"):
        folder_mode().build(make_ctx(config))


def test_missing_folder_fails_loudly(tmp_config: Any) -> None:
    """A wrong folder path names the path it looked at."""
    with pytest.raises(PictureFolderError, match="pictures"):
        folder_mode().build(make_ctx(folder_config(tmp_config)))


def test_dry_run_picks_but_never_marks_used(tmp_config: Any) -> None:
    """A dry run previews the pick; only a stored material marks the picture used."""
    config = folder_config(tmp_config)
    add_picture(tmp_config.repo_root / "pictures", "a.jpg")

    first = folder_mode().build(make_ctx(config, dry_run=True))
    second = folder_mode().build(make_ctx(config, dry_run=True))

    assert first.elements == second.elements == (used_key("a.jpg"),)
