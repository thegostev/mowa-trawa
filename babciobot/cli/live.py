"""Live wiring for a mode run: the real store and the real Telegram poster.

``cli`` is the only layer allowed to touch both ``materials`` and ``delivery``, so the
adapters between them live here. ``run_mode`` builds these only for a run that actually
sends; ``--dry-run`` keeps the print placeholder and never resolves the bot token.
"""

from __future__ import annotations

import json

from babciobot.config import Config, GroupConfig
from babciobot.db.schema import connect, utc_now_iso
from babciobot.delivery import Delivery, SpoilerPart, SqliteGroupChatIdStore
from babciobot.materials import MaterialsRepository
from babciobot.modes.base import MaterialDraft, MaterialStore, Poster, ReportDraft


class RepositoryMaterialStore:
    """Persist a mode's draft in the ``materials`` table and return its id."""

    def __init__(self, repository: MaterialsRepository, *, group_slug: str) -> None:
        """Args:
        repository: An open :class:`MaterialsRepository` from :func:`babciobot.db.schema.connect`.
        group_slug: The ``[groups.<slug>]`` key this run posts for (LAG-1201).
        """
        self._repository = repository
        self._group_slug = group_slug

    def save(self, material: MaterialDraft) -> int:
        """Insert the draft as ``created`` and return its id.

        The mode text is stored as JSON so a real mode can later put a richer structure in
        the same column without a schema change. ``hidden``, ``elements`` and ``parts``
        travel with it: delivery needs the spoiler fragments, the mode's next run needs the
        items it must not repeat, and the parts let a crashed series be diagnosed.
        """
        content: dict[str, object] = {"text": material.text}
        if material.hidden:
            content["hidden"] = list(material.hidden)
        if material.elements:
            content["elements"] = list(material.elements)
        if material.parts:
            content["parts"] = [
                {"text": part.text, "hidden": list(part.hidden)}
                for part in material.parts
            ]
        stored = self._repository.create(
            mode=material.mode,
            group_slug=self._group_slug,
            content_json=json.dumps(content, ensure_ascii=False),
            answer_key_json=(
                None
                if material.answer_key is None
                else json.dumps({"text": material.answer_key}, ensure_ascii=False)
            ),
            now_iso=utc_now_iso(),
        )
        return stored.id

    def mark_posted(self, material_id: int) -> None:
        """Do nothing: delivery already stamped the real message id on this material.

        ``Delivery`` calls ``MaterialsRepository.mark_posted`` itself as soon as Telegram
        accepts the message; the runner's second call carries no message id and must not
        overwrite that row.
        """


class DeliveryPoster:
    """Adapt :class:`babciobot.delivery.Delivery` to the runner's ``Poster`` protocol."""

    def __init__(self, delivery: Delivery) -> None:
        """Args:
        delivery: A wired sender for the configured group.
        """
        self._delivery = delivery

    def post(self, material: MaterialDraft, material_id: int) -> None:
        """Post the material with its Work button, hiding the spoiler fragments.

        A material with ``photo`` goes out as a photo with ``text`` as its caption
        (picture, LAG-1177); a material with ``parts`` goes out as one message per part
        (flashcards, LAG-1214); the rest keep the one-message path.
        """
        if material.photo is not None:
            self._delivery.post_photo(material_id, material.photo, material.text)
            return
        if material.parts:
            self._delivery.post_spoiler_series(
                material_id,
                tuple(
                    SpoilerPart(text=part.text, hidden=part.hidden)
                    for part in material.parts
                ),
            )
            return
        if material.hidden:
            self._delivery.post_spoiler(
                material_id, material.text, hidden=material.hidden
            )
            return
        self._delivery.post_text(material_id, material.text)

    def post_report(self, report: ReportDraft) -> None:
        """Post a mode report as plain text, with no Work button."""
        self._delivery.post_plain_text(report.text)

    def post_error(self, message: str) -> None:
        """Post a short failure notice so a broken run is visible in the group."""
        self._delivery.post_plain_text(f"⚠️ {message}")


def build_live(config: Config, group: GroupConfig) -> tuple[MaterialStore, Poster]:
    """Open the database and build the real store and Telegram poster for one group run.

    Args:
        config: The run's effective config (``Config.for_group`` already applied).
        group: The resolved group; its chat id is where this run posts (LAG-1201).

    Raises:
        ConfigError: if the bot token or bot username is missing, or the group chat id is
            still unset.
        SchemaError: if the database cannot be opened.
    """
    conn = connect(config.storage.db_path)
    repository = MaterialsRepository(conn)
    delivery = Delivery.from_config(
        config,
        repository,
        group_chat_id=group.chat_id,
        runtime_config=SqliteGroupChatIdStore(conn),
    )
    return RepositoryMaterialStore(repository, group_slug=group.slug), DeliveryPoster(delivery)
