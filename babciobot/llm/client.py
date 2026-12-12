"""LLM client — config-driven, one retry/timeout policy, every attempt logged.

Wraps the OpenAI-compatible API (Ollama Cloud by default). Design points, all from T-04:

* Base URL, model id, and per-job model choice live in ``config.toml`` — never in code.
  Swapping the endpoint or model is a one-line config edit (the correctness escape hatch).
* One retry/timeout policy, owned here: the OpenAI SDK's own retry is disabled
  (``max_retries=0``) so there is a single loop covering both transport failures and
  JSON-validation failures.
* Ollama Cloud has no structured-output support, so ``complete_json`` asks for JSON in the
  prompt and validates with a Pydantic model client-side, retrying once on a bad response.
* Cloud models get retired, so ``NotFoundError`` is mapped to a clear ``ModelNotAvailable``.
* When the primary fails with a transport error, a retired model, or bad JSON after
  retries, the job's fallback model (``[models.fallback]``, LAG-1199) is tried exactly
  once, and which model answered is visible in ``llm_calls``.
* Every attempt (success or failure) is written to the ``llm_calls`` log with tokens,
  latency, and status — cost and slowness stay visible later.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, TypeVar

import openai
from pydantic import BaseModel, ValidationError

from babciobot.config import Config, get_api_key
from babciobot.llm.logging import LlmCallsLog

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

# Transport errors worth retrying (transient).
_RETRYABLE_TRANSPORT = (
    openai.APITimeoutError,
    openai.APIConnectionError,
    openai.RateLimitError,
    openai.InternalServerError,
)


class LlmClientError(Exception):
    """Base class for LLM client failures."""


class ModelNotAvailable(LlmClientError):
    """The configured model was not found (likely retired or misspelled)."""


class AuthError(LlmClientError):
    """Authentication failed — bad or missing API key."""


class JobNotConfigured(LlmClientError):
    """No model is configured for the requested job."""


class BadJsonResponse(LlmClientError):
    """The model response could not be parsed as JSON for the schema after retries."""


class TransportError(LlmClientError):
    """A transport failure exhausted its retries (timeout, connection, rate limit)."""


def _strip_fences(text: str) -> str:
    """Strip a single pair of leading/trailing markdown code fences if present."""
    s = text.strip()
    if s.startswith("```"):
        first_nl = s.find("\n")
        s = s[first_nl + 1 :] if first_nl != -1 else s[3:]
        if s.endswith("```"):
            s = s[: -3]
    return s.strip()


def _usage_tokens(usage: Any) -> tuple[int | None, int | None, int | None]:
    """Pull token counts from an OpenAI usage object, tolerating ``None``."""
    if usage is None:
        return None, None, None
    return (
        getattr(usage, "prompt_tokens", None),
        getattr(usage, "completion_tokens", None),
        getattr(usage, "total_tokens", None),
    )


def _json_instruction(schema_model: type[BaseModel]) -> str:
    """Build the prompt instruction asking for schema-conformant JSON only."""
    schema = schema_model.model_json_schema()
    return (
        "Respond with ONLY valid JSON matching this JSON schema. "
        "No prose, no markdown code fences, no commentary before or after.\n\n"
        f"{json.dumps(schema, ensure_ascii=False, indent=2)}"
    )


def _require_user_turn(job: str, messages: list[dict[str, str]]) -> None:
    """Refuse a request with no user message before it is sent.

    Ollama Cloud answers a system-only request with empty content (finish_reason
    ``load``, 0 tokens), which would otherwise surface later as a baffling JSON error.
    """
    if not any(message.get("role") == "user" for message in messages):
        raise LlmClientError(
            f"Job {job!r} sent no user message. Ollama Cloud returns an empty answer for a "
            "system-only request: put the prompt (or the input) in a user message."
        )


class LLMClient:
    """Config-driven OpenAI-compatible LLM client with retry, fallback and per-attempt log.

    Args:
        config: Loaded ``Config``.
        api_key: Override the API key (else resolved from env/.env via ``get_api_key``).
        client: Inject an OpenAI-compatible client (tests pass a fake). If None, a real
            ``openai.OpenAI`` is built with ``max_retries=0`` so this class owns retries.
        log: Inject an ``LlmCallsLog`` (tests use a temp DB). If None, one is created
            from ``config.storage.db_path``.
    """

    def __init__(
        self,
        config: Config,
        *,
        api_key: str | None = None,
        client: Any = None,
        log: LlmCallsLog | None = None,
    ) -> None:
        self.config = config
        self.max_retries = config.llm.max_retries
        self.backoff_seconds = config.llm.retry_backoff_seconds
        if client is not None:
            self._client = client
        else:
            if api_key is None:
                api_key = get_api_key(config)
            self._client = openai.OpenAI(
                base_url=config.llm.base_url,
                api_key=api_key,
                max_retries=0,
                timeout=config.llm.timeout_seconds,
            )
        self._log = log if log is not None else LlmCallsLog(config.storage.db_path)

    def complete(
        self,
        job: str,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
    ) -> str:
        """Run a completion for ``job`` and return the raw text content.

        Falls back to the job's configured fallback model once when the primary fails
        with a transport error, a retired model, or bad JSON after retries (LAG-1199).
        """
        return self._complete(job, messages, model=model, parse=lambda c: c)

    def complete_json(
        self,
        job: str,
        messages: list[dict[str, str]],
        schema_model: type[T],
        *,
        model: str | None = None,
    ) -> T:
        """Run a completion for ``job`` and return a validated ``schema_model`` instance.

        Appends a prompt instruction to emit JSON matching ``schema_model``'s schema, then
        parses and validates the response. Retries once (per ``max_retries``) on a
        transport failure or a parse/validation failure, then falls back once.
        """
        instruction = _json_instruction(schema_model)
        full_messages = list(messages) + [{"role": "system", "content": instruction}]

        def parse(content: str) -> T:
            data = json.loads(_strip_fences(content))
            return schema_model.model_validate(data)

        return self._complete(job, full_messages, model=model, parse=parse)

    def _resolve_model(self, job: str, model: str | None) -> str:
        if model is not None:
            return model
        try:
            return self.config.model_for(job)
        except Exception as exc:  # ConfigError
            raise JobNotConfigured(str(exc)) from exc

    def _complete(
        self,
        job: str,
        messages: list[dict[str, str]],
        *,
        model: str | None,
        parse: Any,
    ) -> Any:
        """Run the job on its primary model, then once on the fallback if it failed.

        The fallback fires when the primary failed with a transport error, a retired
        model (404), or bad JSON after the primary's retries (LAG-1199). Auth failures
        and caller mistakes (no user turn, unknown job) are not fallback territory: a
        different model answers none of those. The fallback is tried exactly once, and if
        it fails too, the *primary* error is raised so the message keeps pointing at the
        config id that needs fixing. Which model answered is visible in ``llm_calls`` —
        every attempt row carries its own model id.
        """
        _require_user_turn(job, messages)
        primary = self._resolve_model(job, model)
        try:
            return self._run_model_attempts(
                job, messages, primary, parse, attempts=self.max_retries + 1
            )
        except (ModelNotAvailable, BadJsonResponse, TransportError) as exc:
            return self._fallback_or_raise(job, messages, primary, parse, exc)

    def _fallback_or_raise(
        self,
        job: str,
        messages: list[dict[str, str]],
        primary: str,
        parse: Any,
        exc: LlmClientError,
    ) -> Any:
        """Try the job's fallback model once; on any failure re-raise the primary error."""
        fallback = self.config.fallback_model_for(job)
        if fallback is None or fallback == primary:
            raise exc
        log.warning(
            "job %s: primary model %s failed (%s: %s); trying fallback %s once",
            job,
            primary,
            type(exc).__name__,
            exc,
            fallback,
        )
        try:
            return self._run_model_attempts(job, messages, fallback, parse, attempts=1)
        except Exception as fallback_exc:  # noqa: BLE001 - every failure ends in the raise
            log.error(
                "job %s: fallback model %s also failed (%s: %s); raising the primary "
                "error so the config line to fix is named",
                job,
                fallback,
                type(fallback_exc).__name__,
                fallback_exc,
            )
            raise exc from fallback_exc

    def _run_model_attempts(
        self,
        job: str,
        messages: list[dict[str, str]],
        model_id: str,
        parse: Any,
        *,
        attempts: int,
    ) -> Any:
        """Call one model up to ``attempts`` times and return the parsed result.

        Raises:
            ModelNotAvailable: the endpoint does not serve ``model_id`` (404). Not retried.
            AuthError: authentication failed. Not retried, never worth a fallback.
            TransportError: a retryable transport failure outlived ``attempts``.
            BadJsonResponse: the response never validated against the schema.
            LlmClientError: any other (non-retryable) API error.
        """
        for attempt in range(1, attempts + 1):
            start = time.monotonic()
            try:
                resp = self._client.chat.completions.create(
                    model=model_id, messages=messages
                )
            except openai.NotFoundError as exc:
                self._log_attempt(
                    job, model_id, attempt, start, status="error", error=str(exc)
                )
                raise ModelNotAvailable(
                    f"Model {model_id!r} not found — it may be retired or misspelled. "
                    "Update [models] in config.toml."
                ) from exc
            except (openai.AuthenticationError, openai.PermissionDeniedError) as exc:
                self._log_attempt(
                    job, model_id, attempt, start, status="error", error=str(exc)
                )
                raise AuthError(f"Authentication failed: {exc}") from exc
            except _RETRYABLE_TRANSPORT as exc:
                self._log_attempt(
                    job, model_id, attempt, start, status="error", error=str(exc)
                )
                if attempt < attempts:
                    self._sleep()
                    continue
                raise TransportError(
                    f"{model_id}: transport failed after {attempt} attempt(s): {exc}"
                ) from exc
            except openai.APIError as exc:
                # Non-retryable API error (e.g. BadRequestError) — don't loop.
                self._log_attempt(
                    job, model_id, attempt, start, status="error", error=str(exc)
                )
                raise LlmClientError(f"{model_id}: {exc}") from exc

            # Transport succeeded — extract content + tokens.
            content = resp.choices[0].message.content
            p_tok, c_tok, t_tok = _usage_tokens(resp.usage)

            try:
                result = parse(content)
            except (json.JSONDecodeError, ValidationError) as exc:
                self._log_attempt(
                    job,
                    model_id,
                    attempt,
                    start,
                    status="error",
                    error=f"bad json: {exc}",
                    response_preview=content,
                    prompt_tokens=p_tok,
                    completion_tokens=c_tok,
                    total_tokens=t_tok,
                )
                if attempt < attempts:
                    self._sleep()
                    continue
                raise BadJsonResponse(
                    f"{model_id}: response was not valid JSON for the schema "
                    f"after {attempt} attempt(s): {exc}"
                ) from exc

            self._log_attempt(
                job,
                model_id,
                attempt,
                start,
                status="ok",
                response_preview=content,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=t_tok,
            )
            return result

        # Unreachable: the loop always returns or raises.
        raise LlmClientError("unreachable")  # pragma: no cover

    def _log_attempt(
        self,
        job: str,
        model: str,
        attempt: int,
        start: float,
        *,
        status: str,
        error: str | None = None,
        response_preview: str | None = None,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        total_tokens: int | None = None,
    ) -> None:
        latency_ms = int((time.monotonic() - start) * 1000)
        self._log.log_call(
            job=job,
            model=model,
            attempt=attempt,
            status=status,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            latency_ms=latency_ms,
            error=error,
            response_preview=response_preview,
        )

    def _sleep(self) -> None:
        if self.backoff_seconds > 0:
            time.sleep(self.backoff_seconds)

    def close(self) -> None:
        self._log.close()