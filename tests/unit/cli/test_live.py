"""Tests for the live wiring a real mode run uses: SQLite store + Telegram poster."""

from __future__ import annotations

import json
from typing import Any

from babciobot.cli.live import DeliveryPoster, RepositoryMaterialStore
from babciobot.cli.run_mode import run
from babciobot.db.schema import connect, init_db
from babciobot.materials import MaterialsRepository, MaterialStatus
from babciobot.modes.base import MaterialDraft, Part, ReportDraft


def _store(tmp_path: Any) -> tuple[RepositoryMaterialStore, MaterialsRepository]:
    """Return a live store backed by a fresh temp database and its repository."""
    db_path = tmp_path / "data" / "live.db"
    init_db(db_path)
    repository = MaterialsRepository(connect(db_path))
    return RepositoryMaterialStore(repository, group_slug="ania-piotr"), repository


def test_save_writes_a_created_material_with_its_group_key(tmp_path: Any) -> None:
    store, repository = _store(tmp_path)

    material_id = store.save(
        MaterialDraft(mode="template", text="Cześć", answer_key="Hello")
    )

    stored = repository.get(material_id)
    assert stored is not None
    assert stored.mode == "template"
    assert stored.group_slug == "ania-piotr"
    assert stored.status is MaterialStatus.CREATED
    assert json.loads(stored.content_json) == {"text": "Cześć"}
    assert stored.answer_key_json is not None
    assert json.loads(stored.answer_key_json) == {"text": "Hello"}


def test_save_persists_the_parts_for_a_crashed_run(tmp_path: Any) -> None:
    """Parts travel with the row so a failed series can be diagnosed without the draft."""
    store, repository = _store(tmp_path)

    material_id = store.save(
        MaterialDraft(
            mode="flashcards",
            text="1. Я йду до школи.\n🇵🇱 Idę do szkoły.",
            hidden=("Idę do szkoły.",),
            parts=(Part(text="1. Я йду до школи.\n🇵🇱 Idę do szkoły.", hidden=("Idę do szkoły.",)),),
        )
    )

    stored = repository.get(material_id)
    assert stored is not None
    assert json.loads(stored.content_json)["parts"] == [
        {"text": "1. Я йду до школи.\n🇵🇱 Idę do szkoły.", "hidden": ["Idę do szkoły."]}
    ]


def test_mark_posted_does_not_overwrite_the_real_message_id(tmp_path: Any) -> None:
    store, repository = _store(tmp_path)
    material_id = store.save(MaterialDraft(mode="template", text="x"))
    assert repository.mark_posted(material_id, group_message_id=42, now_iso="2026-01-02T03:04:05+00:00")

    store.mark_posted(material_id)  # the runner's second call is a no-op

    stored = repository.get(material_id)
    assert stored is not None
    assert stored.status is MaterialStatus.POSTED
    assert stored.group_message_id == 42


class FakeDelivery:
    """Records what the poster adapter asks delivery to send."""

    def __init__(self) -> None:
        self.text: list[tuple[int, str]] = []
        self.spoilers: list[tuple[int, str, tuple[str, ...]]] = []
        self.series: list[tuple[int, tuple[tuple[str, tuple[str, ...]], ...]]] = []
        self.photos: list[tuple[int, bytes, str]] = []
        self.reports: list[str] = []

    def post_text(self, material_id: int, text: str) -> None:
        """Record a material post."""
        self.text.append((material_id, text))

    def post_spoiler(self, material_id: int, text: str, *, hidden: Any) -> None:
        """Record a spoiler post."""
        self.spoilers.append((material_id, text, tuple(hidden)))

    def post_spoiler_series(self, material_id: int, parts: Any) -> None:
        """Record a one-message-per-part post."""
        self.series.append(
            (material_id, tuple((part.text, tuple(part.hidden)) for part in parts))
        )

    def post_photo(self, material_id: int, photo: bytes, caption: str) -> None:
        """Record a photo post."""
        self.photos.append((material_id, photo, caption))

    def post_plain_text(self, text: str) -> None:
        """Record a plain report post."""
        self.reports.append(text)


def test_delivery_poster_maps_material_report_and_error() -> None:
    delivery = FakeDelivery()
    poster = DeliveryPoster(delivery)  # type: ignore[arg-type]

    poster.post(MaterialDraft(mode="template", text="materiał"), 7)
    poster.post_report(ReportDraft(text="heartbeat"))
    poster.post_error("boom")

    assert delivery.text == [(7, "materiał")]
    assert delivery.reports[0] == "heartbeat"
    assert delivery.reports[1].startswith("⚠️")


def test_delivery_poster_uses_the_spoiler_path_when_the_material_has_hidden_parts() -> None:
    """Flashcards hide their Polish, so the adapter must not send plain text."""
    delivery = FakeDelivery()
    poster = DeliveryPoster(delivery)  # type: ignore[arg-type]

    poster.post(
        MaterialDraft(
            mode="flashcards",
            text="1. Я йду до школи.\n🇵🇱 Idę do szkoły.",
            hidden=("Idę do szkoły.",),
            elements=("Я йду до школи.",),
        ),
        9,
    )

    assert delivery.text == []
    assert delivery.spoilers == [
        (9, "1. Я йду до школи.\n🇵🇱 Idę do szkoły.", ("Idę do szkoły.",))
    ]


def test_delivery_poster_posts_a_part_series_when_the_material_has_parts() -> None:
    """A material with parts is sent as one message per part, not one combined message."""
    delivery = FakeDelivery()
    poster = DeliveryPoster(delivery)  # type: ignore[arg-type]
    parts = (
        Part(text="1. Я йду до школи.\n🇵🇱 Idę do szkoły.", hidden=("Idę do szkoły.",)),
        Part(text="2. Mam dużo pracy.\n🇵🇱 Mam dużo pracy.", hidden=("Mam dużo pracy.",)),
    )

    poster.post(
        MaterialDraft(
            mode="flashcards",
            text="\n\n".join(part.text for part in parts),
            hidden=("Idę do szkoły.", "Mam dużo pracy."),
            parts=parts,
        ),
        9,
    )

    assert delivery.text == []
    assert delivery.spoilers == []
    assert delivery.series == [
        (9, tuple((part.text, part.hidden) for part in parts))
    ]


def test_delivery_poster_uses_the_photo_path_when_the_material_has_a_photo() -> None:
    """A picture material sends the bytes as a photo, caption being its text."""
    delivery = FakeDelivery()
    poster = DeliveryPoster(delivery)  # type: ignore[arg-type]

    poster.post(
        MaterialDraft(mode="picture", text="Opisz zdjęcie.", photo=b"png-bytes"),
        11,
    )

    assert delivery.text == [] and delivery.spoilers == [] and delivery.series == []
    assert delivery.photos == [(11, b"png-bytes", "Opisz zdjęcie.")]


def test_dry_run_never_resolves_the_bot_token(tmp_config: Any, capsys: Any) -> None:
    exit_code = run("template", tmp_config, dry_run=True)

    assert exit_code == 0
    assert "dry-run: mode=template group=main would post:" in capsys.readouterr().out
