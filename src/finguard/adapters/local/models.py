"""Language-model narrative providers: OpenAI-compatible client and record/replay wrapper."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

import httpx

from finguard.agent.prompting import build_messages, parse_claims, prompt_hash
from finguard.domain.models import NarrativeDraft, NarrativeRequest
from finguard.errors import InvestigationError
from finguard.ports import ModelProvider


class OpenAICompatibleModelProvider:
    """Composes narratives through any OpenAI-compatible chat completions endpoint.

    Works with a local server (for example Ollama or Foundry Local) or a hosted deployment.
    """

    name = "openai-compatible"

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        api_key: str | None = None,
        timeout: float = 120.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._api_key = api_key
        self._timeout = timeout
        self._transport = transport

    def compose_narrative(self, request: NarrativeRequest) -> NarrativeDraft:
        messages = build_messages(request)
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        body = {
            "model": self.model,
            "messages": messages,
            "temperature": 0,
            "response_format": {"type": "json_object"},
        }
        try:
            with httpx.Client(timeout=self._timeout, transport=self._transport) as client:
                response = client.post(
                    f"{self.base_url}/chat/completions", json=body, headers=headers
                )
                response.raise_for_status()
                content = response.json()["choices"][0]["message"]["content"]
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            raise InvestigationError(f"Model request failed: {type(exc).__name__}") from exc
        generated_at = max(i.retrieved_at for i in request.evidence)
        return NarrativeDraft(
            provider=self.name,
            model=self.model,
            claims=parse_claims(content),
            prompt_hash=prompt_hash(messages),
            generated_at=generated_at,
        )


class ReplayModelProvider:
    """Wraps a provider and replays recorded narratives so LLM-mode runs are reproducible.

    The cassette is keyed by a hash of the exact prompt. Modes: replay (never call the model),
    record (always call and store) and auto (replay when recorded, otherwise record).
    """

    def __init__(
        self,
        cassette: Path,
        mode: Literal["replay", "record", "auto"] = "replay",
        inner: ModelProvider | None = None,
    ) -> None:
        if mode in ("record", "auto") and inner is None:
            raise InvestigationError(f"Cassette mode {mode} needs an inner provider")
        self._cassette = cassette
        self._mode = mode
        self._inner = inner
        self.name = f"replay({inner.name if inner else 'cassette'})"
        self.model = inner.model if inner else None

    def _load(self) -> dict[str, dict]:
        if not self._cassette.exists():
            return {}
        return json.loads(self._cassette.read_text(encoding="utf-8")).get("entries", {})

    def compose_narrative(self, request: NarrativeRequest) -> NarrativeDraft:
        key = prompt_hash(build_messages(request))
        entries = self._load()
        if self._mode in ("replay", "auto") and key in entries:
            return NarrativeDraft.model_validate(entries[key])
        if self._mode == "replay" or self._inner is None:
            raise InvestigationError(f"No recording for prompt {key[:12]} in {self._cassette.name}")
        draft = self._inner.compose_narrative(request)
        entries[key] = json.loads(draft.model_dump_json())
        self._cassette.parent.mkdir(parents=True, exist_ok=True)
        self._cassette.write_text(
            json.dumps({"version": 1, "entries": entries}, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        return draft
