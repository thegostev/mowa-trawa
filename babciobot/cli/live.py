"""Live wiring for a mode run: the real store and the real Telegram poster.

``cli`` is the only layer allowed to touch both ``materials`` and ``delivery``, so the
adapters between them live here. ``run_mode`` builds these only for a run that actually
sends; ``--dry-run`` keeps the print placeholder and never resolves the bot token.
"""

from __future__ import annotations

import json

from babciobot.config import Config
from babciobot.db.schema import connect, utc_now_iso
from babciobot.delivery import Delivery, SqliteGroupChatIdStore
from babciobot.materials import MaterialsRepository
from babciobot.modes.base import MaterialDraft, MaterialStore, Poster, ReportDraft


class RepositoryMaterialStore:
    """Persist a mode's draft in the ``materials`` table and return its id."""

    def __init__(self, repository: MaterialsRepository) -> None:
        """Args:
        repository: An open :class:`MaterialsRepository` from :func:`babciobot.db.schema.connect`.
        """
        self._repository = repository

    def save(self, material: MaterialDraft) -> int:
        """Insert the draft as ``created`` and return its id.

        The mode text is stored as JSON so a real mode can later put a richer structure in
        the same column without a schema change. ``hidden`` and ``elements`` travel with
        it: delivery needs the spoiler fragments, and the mode's next run needs the items
        it must not repeat.
        """
        content: dict[str, object] = {"text": material.text}
        if material.hidden:
            content["hidden"] = list(material.hidden)
        if material.elements:
            content["elements"] = list(material.elements)
        stored = self._repository.create(
            mode=material.mode,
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
        """Post the material with its Work button, hiding the spoiler fragments."""
        if material.hidden:
            self._delivery.post_spoiler(
                material_id, material.text, hidden=material.hidden
            )
            return
        self._delivery.post_text(material_id, material.text)

    def post_report(self, report: ReportDraft) -> None:
        """Post a mode report as plain text, with no Discuss button."""
        self._delivery.post_plain_text(report.text)

    def post_error(self, message: str) -> None:
        """Post a short failure notice so a broken run is visible in the group."""
        self._delivery.post_plain_text(f"⚠️ {message}")


def build_live(config: Config) -> tuple[MaterialStore, Poster]:
    """Open the database and build the real store and Telegram poster for one run.

    Raises:
        ConfigError: if the bot token, group id or bot username is missing.
        SchemaError: if the database cannot be opened.
    """
    conn = connect(config.storage.db_path)
    repository = MaterialsRepository(conn)
    delivery = Delivery.from_config(
        config,
        repository,
        runtime_config=SqliteGroupChatIdStore(conn),
    )
    return RepositoryMaterialStore(repository), DeliveryPoster(delivery)
