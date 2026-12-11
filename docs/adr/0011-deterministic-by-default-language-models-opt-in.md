---
title: ADR 0011 Deterministic by default, language models opt in with replay
description: Decision to run on a deterministic composer by default, to add language models through explicit configuration, and to record and replay their output for repeatable runs
author: FinGuard AI team
ms.date: 2026-12-08
ms.topic: concept
keywords:
  - deterministic baseline
  - language model
  - record and replay
  - cassette
---

## Status

Accepted.

## Context

Tests, demonstrations and the regression baseline need the same input to give the same case. A language model gives varying output, needs an endpoint and a key, costs money per call and can be unavailable. No model endpoint is available to the proof of concept yet, yet the design must accept a model without changing the controls around it.

## Decision

The default profile uses `adapters.model: deterministic` and `adapters.orchestrator: scripted`. A language model is an explicit opt-in.

* `DeterministicModelProvider` in `src/finguard/agent/composer.py` writes the narrative from templates (ADR 0004). It is the regression baseline.
* `OpenAICompatibleModelProvider` in `src/finguard/adapters/local/models.py` calls any OpenAI-compatible chat completions endpoint with temperature 0 and a JSON response format. The prompt in `src/finguard/agent/prompting.py` delimits the evidence as untrusted data. The API key comes from the environment variable that `model.api_key_env` names, never from the profile. A transport error or a malformed response raises `InvestigationError`, and the case is stored as failed.
* `ReplayModelProvider` wraps a provider with a cassette keyed by the hash of the exact prompt. Mode `replay` never calls the model and fails when no recording exists, `record` always calls and stores, and `auto` replays when a recording exists and records otherwise.
* `AgentFrameworkModelProvider` in `src/finguard/agent/maf_runner.py` composes narratives through any Agent Framework chat client. Foundry is the mapped Azure target of the model port (`adapters.model: foundry`).
* Profile validation in `src/finguard/config/profile.py` refuses the `agent_framework` orchestrator with the deterministic model, `openai_compatible` without `model.base_url` and `model.model`, and a cassette mode without a cassette.
* A model never changes the controls. Its draft passes the same claim verifier (ADR 0003), and the scorecard marks the run as `llm` mode so that its results are not mixed with the baseline (ADR 0010).

## Consequences

Positive:

* The default run needs no network, key or model, so tests and demonstrations are repeatable and CI uses the baseline.
* A model run can be recorded once and replayed in CI, which makes an LLM-mode evaluation repeatable without a live endpoint.
* Every provider meets the same verifier and gate, so a new provider adds no new trust assumption.
* Secrets stay out of profiles and prompts.

Negative:

* No language model has run yet. The prompt, the response parsing and the verifier's tolerance for real model output are exercised with stubs and mock transports only. The first real run may see many claims removed.
* A cassette is keyed by the exact prompt, so any change to evidence, policy text or prompt wording forces a new recording. A replay also hides model drift.
* The deterministic composer writes templated prose, so its quality says nothing about a model's narratives.
* A cassette holds draft claims derived from case evidence and needs the same handling as case data.

## Alternatives considered

* Require a model for every run. Rejected: no endpoint is available, and tests would depend on network and cost.
* Mock the model in tests only, with no replay. Rejected: a real model evaluation could not be re-run in CI.
* Treat temperature 0 as deterministic. Rejected: it does not guarantee identical output across calls or model versions.
* Let the model also plan and score. Rejected: see ADR 0002 and ADR 0004.

## Verification

* `src/finguard/adapters/local/models.py`: the OpenAI-compatible provider and the replay wrapper.
* `src/finguard/agent/composer.py` and `src/finguard/agent/prompting.py`: the baseline composer, the prompt and the response parser.
* `src/finguard/config/factory.py` and `src/finguard/config/profile.py`: provider selection and validation.
* `tests/unit/test_model_providers.py`: well-formed output passes verification, evidence is delimited, malformed output and HTTP errors raise `InvestigationError`, unfaithful output is removed, and replay, record and auto behave as described.
* `tests/unit/test_profile.py`: invalid model and orchestrator combinations are refused.
* `tests/e2e/test_agent_framework_runner.py`: a chat client that returns JSON yields verified claims, and an orchestrator without a chat client is refused.
