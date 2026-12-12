"""The picture mode's folder source: pick a stored picture instead of generating one.

Each picture is an image file plus a same-name ``.txt`` holding an English description
of the scene; the description is the answer key the coach compares the learner's answer
against, exactly like the scene prompt in the generated source. A picture is used at most
once per group: a stored material lists ``picture:<file name>`` in its elements, so the
``materials`` table is the used-list and no schema change is needed. A material marked
``failed`` never reached the group and does not count.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

from babciobot.config import Config
from babciobot.db.schema import connect
from babciobot.materials import MaterialsRepository

IMAGE_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".webp"})
DESCRIPTION_SUFFIX = ".txt"
USED_PREFIX = "picture:"
MAX_PHOTO_BYTES = 10 * 1024 * 1024  # Telegram's sendPhoto limit


class PictureFolderError(Exception):
    """The folder is missing or holds no unused, described picture for this group."""


@dataclass(frozen=True)
class FolderPicture:
    """One picture picked from the folder, ready to post."""

    name: str
    image_bytes: bytes
    description: str


def used_key(name: str) -> str:
    """Return the element a stored material carries to mark ``name`` as used."""
    return f"{USED_PREFIX}{name}"


def read_used(config: Config, mode: str, group_slug: str) -> frozenset[str]:
    """Return the used-keys of every picture this group was already given."""
    if not config.storage.db_path.exists():
        return frozenset()
    conn = connect(config.storage.db_path)
    try:
        elements = MaterialsRepository(conn).elements_for_mode_in_group(mode, group_slug)
    finally:
        conn.close()
    return frozenset(item for item in elements if item.startswith(USED_PREFIX))


def pick_unused(folder: Path, used: Collection[str], *, group_slug: str) -> FolderPicture:
    """Return the first picture (by file name) that is valid and not yet used.

    Raises:
        PictureFolderError: if the folder is missing or no picture is left.
    """
    if not folder.is_dir():
        raise PictureFolderError(
            f"Picture folder {folder} does not exist. Create it or fix "
            f"[modes.picture] folder in config.toml."
        )
    images = sorted(
        path for path in folder.iterdir()
        if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
    )
    skipped: list[str] = []
    for path in images:
        if used_key(path.name) in used:
            continue
        description = _description(path)
        if not description or path.stat().st_size > MAX_PHOTO_BYTES:
            skipped.append(path.name)
            continue
        return FolderPicture(
            name=path.name, image_bytes=path.read_bytes(), description=description
        )
    raise PictureFolderError(_empty_message(folder, len(images), skipped, group_slug))


def _description(image: Path) -> str:
    """Return the stripped text of the image's same-name .txt, or an empty string."""
    sidecar = image.with_suffix(DESCRIPTION_SUFFIX)
    if not sidecar.is_file():
        return ""
    return sidecar.read_text(encoding="utf-8").strip()


def _empty_message(folder: Path, total: int, skipped: list[str], group_slug: str) -> str:
    """Explain why no picture is left and how to fix it."""
    message = (
        f"No unused picture left in {folder} for group {group_slug!r} "
        f"({total} image(s) in the folder). Add an image plus a same-name "
        f"{DESCRIPTION_SUFFIX} description."
    )
    if skipped:
        message += (
            f" Skipped (no description, or over {MAX_PHOTO_BYTES // (1024 * 1024)} MB): "
            + ", ".join(skipped)
        )
    return message
