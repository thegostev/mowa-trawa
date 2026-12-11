"""Tests for the three-sentence flashcards mode: two models, spoilers, no repeats."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import pytest

from babciobot.cli import run_mode
from babciobot.config import ConfigError, ModeConfig, load_config
from babciobot.db.schema import connect, init_db
from babciobot.materials import MaterialsRepository
from babciobot.modes import get_mode
from babciobot.modes.base import MaterialDraft, ModeContext, SystemClock
from babciobot.modes.flashcards import FlashcardsMode, FlashcardsSettings
from babciobot.modes.flashcards.generate import (
    CHECK_JOB,
    WRITE_JOB,
    GenerationError,
    Sentence,
    collect_checked,
)
from babciobot.modes.flashcards.schemas import (
    CheckResult,
    SentencePair,
    SentenceReview,
    SentenceSet,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
UK = ("Я йду до школи.", "Mam dużo pracy.", "Ona lubi sport.")
PL = ("Idę do szkoły.", "Mam dużo pracy.", "Ona lubi sport.")


def pair(index: int) -> SentencePair:
    """One valid writer pair."""
    return SentencePair(ukrainian=UK[index], polish=PL[index])


def ok_reviews(count: int) -> CheckResult:
    """A checker response that approves every pair."""
    return CheckResult(
        reviews=[SentenceReview(index=index, ok=True) for index in range(count)]
    )


class FakeLlm:
    """A scripted LLM seam for both jobs, recording prompts and model ids."""

    def __init__(self) -> None:
        self.write_calls: list[dict[str, Any]] = []
        self.check_calls: list[dict[str, Any]] = []
        self.write_responses: list[SentenceSet] = []
        self.check_responses: list[CheckResult] = []

    def complete_json(
        self,
        job: str,
        messages: list[dict[str, str]],
        schema_model: Any,
        *,
        model: str | None = None,
    ) -> Any:
        """Return the next scripted response for the requested job."""
        if schema_model is SentenceSet:
            assert job == WRITE_JOB
            self.write_calls.append({"messages": messages, "model": model})
            return self.write_responses.pop(0)
        if schema_model is CheckResult:
            assert job == CHECK_JOB
            self.check_calls.append({"messages": messages, "model": model})
            return self.check_responses.pop(0)
        raise AssertionError(f"unexpected schema {schema_model}")


def flashcards_config(tmp_config: Any, **settings: Any) -> Any:
    """Add the two flashcards jobs and optional mode knobs to the test config."""
    return dataclasses.replace(
        tmp_config,
        models={"flashcards_generate": "writer-model", "flashcards_check": "checker-model"},
        modes={"flashcards": ModeConfig(settings=settings)} if settings else {},
    )


def make_mode(llm: FakeLlm, used: tuple[str, ...] = ()) -> FlashcardsMode:
    """Build the mode with a scripted LLM and a fixed list of used sentences."""
    return FlashcardsMode(
        llm_factory=lambda config: llm,
        used_reader=lambda config: used,
    )


def make_ctx(config: Any, repo_root: Path = REPO_ROOT) -> ModeContext:
    """Build a mode context reading prompts from the real repo."""
    return ModeContext(config=config, clock=SystemClock(), repo_root=repo_root)


# --------------------------------------------------------------------- build


def test_registry_exposes_flashcards() -> None:
    """The mode ships registered under the entry-point name the Shortcut uses."""
    mode = get_mode("flashcards")
    assert mode.name == "flashcards"
    assert mode.produces_material is True


def test_build_returns_three_pairs_with_hidden_polish(tmp_config: Any) -> None:
    """The writer drafts, the checker approves, and the Polish travels as spoilers."""
    llm = FakeLlm()
    llm.write_responses = [SentenceSet(sentences=[pair(index) for index in range(3)])]
    llm.check_responses = [ok_reviews(3)]

    material = make_mode(llm).build(make_ctx(flashcards_config(tmp_config)))

    assert isinstance(material, MaterialDraft)
    assert material.mode == "flashcards"
    assert all(sentence in material.text for sentence in UK)
    assert all(sentence in material.text for sentence in PL)
    assert material.hidden == PL
    assert material.elements == UK
    assert "→" in (material.answer_key or "")
    assert llm.write_calls[0]["model"] == "writer-model"
    assert llm.check_calls[0]["model"] == "checker-model"


def test_build_splits_each_sentence_into_its_own_part(tmp_config: Any) -> None:
    """One part per pair, numbered and hiding only that pair's Polish (LAG-1214)."""
    llm = FakeLlm()
    llm.write_responses = [SentenceSet(sentences=[pair(index) for index in range(3)])]
    llm.check_responses = [ok_reviews(3)]

    material = make_mode(llm).build(make_ctx(flashcards_config(tmp_config)))

    assert len(material.parts) == 3
    for index, (part, uk, pl) in enumerate(zip(material.parts, UK, PL, strict=True), start=1):
        assert part.text == f"{index}. {uk}\n🇵🇱 {pl}"
        assert part.hidden == (pl,)
    # The one-message rendering is kept for storage, elements and the coach brief.
    assert material.text == "\n\n".join(part.text for part in material.parts)


def test_both_models_get_the_prompt_as_a_user_message(tmp_config: Any) -> None:
    """Ollama Cloud returns nothing for a system-only request (LAG-1174 live test)."""
    llm = FakeLlm()
    llm.write_responses = [SentenceSet(sentences=[pair(index) for index in range(3)])]
    llm.check_responses = [ok_reviews(3)]

    make_mode(llm).build(make_ctx(flashcards_config(tmp_config)))

    for call in (llm.write_calls[0], llm.check_calls[0]):
        assert [message["role"] for message in call["messages"]] == ["user"]


def test_used_sentences_are_never_repeated(tmp_config: Any) -> None:
    """A sentence from an earlier material is dropped and the writer is asked again."""
    llm = FakeLlm()
    llm.write_responses = [
        SentenceSet(sentences=[pair(0), pair(1), pair(2)]),
        SentenceSet(sentences=[SentencePair(ukrainian="Nowa wiadomość.", polish="Nowa wiadomość.")]),
    ]
    llm.check_responses = [ok_reviews(2), ok_reviews(1)]

    material = make_mode(llm, used=(UK[0],)).build(make_ctx(flashcards_config(tmp_config)))

    assert UK[0] not in material.elements
    assert len(material.elements) == 3
    assert UK[0] in llm.write_calls[1]["messages"][0]["content"]


def test_checker_correction_replaces_the_polish(tmp_config: Any) -> None:
    """A rejected sentence keeps its Ukrainian but takes the checker's corrected Polish."""
    llm = FakeLlm()
    llm.write_responses = [SentenceSet(sentences=[pair(index) for index in range(3)])]
    llm.check_responses = [
        CheckResult(
            reviews=[
                SentenceReview(index=0, ok=True),
                SentenceReview(index=1, ok=False, corrected_polish="Mam dużo roboty."),
                SentenceReview(index=2, ok=True),
            ]
        )
    ]

    material = make_mode(llm).build(make_ctx(flashcards_config(tmp_config)))

    assert material.hidden[1] == "Mam dużo roboty."
    assert "Mam dużo roboty." in material.text


def test_rejection_without_correction_is_replaced_by_the_writer(tmp_config: Any) -> None:
    """A failed pair with no correction is dropped; the next round supplies a new one."""
    llm = FakeLlm()
    llm.write_responses = [
        SentenceSet(sentences=[pair(index) for index in range(3)]),
        SentenceSet(
            sentences=[SentencePair(ukrainian="Idziemy do kina.", polish="Idziemy do kina.")]
        ),
    ]
    llm.check_responses = [
        CheckResult(
            reviews=[
                SentenceReview(index=0, ok=True),
                SentenceReview(index=1, ok=True),
                SentenceReview(index=2, ok=False),
            ]
        ),
        ok_reviews(1),
    ]

    material = make_mode(llm).build(make_ctx(flashcards_config(tmp_config)))

    assert UK[2] not in material.elements
    assert "Idziemy do kina." in material.elements


@pytest.mark.parametrize(
    "bad",
    [
        SentencePair(ukrainian="Tak.", polish="Tak."),  # one word
        SentencePair(ukrainian="To jest bardzo długie zdanie na lekcję.", polish="x"),
    ],
)
def test_word_range_violations_are_replaced(tmp_config: Any, bad: SentencePair) -> None:
    """A sentence outside 2-6 words never reaches the learner."""
    llm = FakeLlm()
    llm.write_responses = [
        SentenceSet(sentences=[bad]),
        SentenceSet(sentences=[pair(index) for index in range(3)]),
    ]
    llm.check_responses = [ok_reviews(3)]

    material = make_mode(llm).build(make_ctx(flashcards_config(tmp_config)))

    assert bad.ukrainian not in material.elements
    assert len(material.elements) == 3


def test_same_model_for_writer_and_checker_is_a_config_error(tmp_config: Any) -> None:
    """The checker must be a second, different model - same id is refused."""
    config = flashcards_config(tmp_config, writer_model="same", checker_model="same")
    llm = FakeLlm()

    with pytest.raises(ConfigError, match="different model"):
        make_mode(llm).build(make_ctx(config))
    assert llm.write_calls == []


def test_example_config_resolves_two_different_models() -> None:
    """The committed example is a working starting point: 3 sentences, two model ids."""
    settings = FlashcardsSettings.from_config(load_config(REPO_ROOT / "config.example.toml", load_secrets=False))

    assert (settings.count, settings.min_words, settings.max_words) == (3, 2, 6)
    assert settings.writer_model != settings.checker_model


def test_generation_fails_loudly_when_the_models_cannot_fill_the_set() -> None:
    """A writer that keeps returning used sentences is a run failure, not a short post."""

    class Stubborn:
        def write(self, *, count: int, used: tuple[str, ...]) -> tuple[Sentence, ...]:
            return (Sentence(UK[0], PL[0]),)

        def check(self, sentences: tuple[Sentence, ...]) -> tuple[Any, ...]:
            raise AssertionError("no candidate should reach the checker")

    with pytest.raises(GenerationError, match="Could not produce 3"):
        collect_checked(
            count=3,
            min_words=2,
            max_words=6,
            used=(UK[0],),
            writer=Stubborn(),
            checker=Stubborn(),
        )


def test_coach_brief_hands_over_the_answer_key(tmp_config: Any) -> None:
    """The coach sees the Ukrainian/Polish pairs, not a summary."""
    material = MaterialDraft(
        mode="flashcards",
        text="1. Я йду до школи.\n🇵🇱 Idę do szkoły.",
        answer_key="1. Я йду до школи. → Idę do szkoły.",
        hidden=("Idę do szkoły.",),
        elements=("Я йду до школи.",),
    )
    brief = make_mode(FakeLlm()).coach_brief(material)

    assert "Ukrainian → Polish" in brief
    assert "Я йду до школи. → Idę do szkoły." in brief


def test_on_reply_defers_to_the_coach(tmp_config: Any) -> None:
    """A doubt in a talk needs the persona, so flashcards returns None (ADR 0002)."""

    class FakeTalk:
        material_id = 1

    assert make_mode(FakeLlm()).on_reply(FakeTalk(), "czy to dobrze?") is None


# ---------------------------------------------------------------- runner wiring


class RecordingStore:
    """A store that records the draft it was asked to save."""

    def __init__(self) -> None:
        self.saved: list[MaterialDraft] = []

    def save(self, material: MaterialDraft) -> int:
        """Record and return an id."""
        self.saved.append(material)
        return 1

    def mark_posted(self, material_id: int) -> None:
        """No-op."""


def test_runner_dry_run_prints_checked_pairs_and_stores_nothing(
    tmp_config: Any, monkeypatch: Any, capsys: Any
) -> None:
    """``--dry-run`` still runs both models, then prints the pairs without storing."""
    llm = FakeLlm()
    llm.write_responses = [SentenceSet(sentences=[pair(index) for index in range(3)])]
    llm.check_responses = [ok_reviews(3)]
    mode = make_mode(llm)
    monkeypatch.setattr(run_mode, "get_mode", lambda name: mode)
    store = RecordingStore()

    config = dataclasses.replace(flashcards_config(tmp_config), repo_root=REPO_ROOT)
    code = run_mode.run("flashcards", config, dry_run=True, store=store)

    out = capsys.readouterr().out
    assert code == 0
    assert "dry-run" in out
    assert UK[0] in out and PL[0] in out
    assert store.saved == []
    assert len(llm.write_calls) == 1 and len(llm.check_calls) == 1


def test_store_persists_hidden_and_elements(tmp_path: Any) -> None:
    """A later run can read the elements back and refuse to repeat them."""
    db_path = tmp_path / "bot.db"
    init_db(db_path)
    conn = connect(db_path)
    try:
        repository = MaterialsRepository(conn)
        from babciobot.cli.live import RepositoryMaterialStore

        store = RepositoryMaterialStore(repository, group_slug="ania-piotr")
        store.save(
            MaterialDraft(
                mode="flashcards",
                text="1. Я йду до школи.\n🇵🇱 Idę do szkoły.",
                hidden=("Idę do szkoły.",),
                elements=("Я йду до школи.",),
            )
        )
        assert repository.elements_for_mode("flashcards") == ("Я йду до школи.",)
    finally:
        conn.close()
