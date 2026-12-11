---
title: ADR 0012 Technology choices
description: Languages, frameworks and libraries chosen for the FinGuard AI proof of concept, the reasons for them and the note on the missing dependency lock file
author: FinGuard AI team
ms.date: 2026-12-08
ms.topic: concept
keywords:
  - technology stack
  - Python
  - FastAPI
  - uv
---

## Status

Accepted.

## Context

The proof of concept needs one stack that runs on a developer machine without cloud access, integrates with Microsoft Agent Framework, exposes a typed API to a case workspace UI, trains and explains a small risk model, and stores lakehouse-style tables that load into Fabric later. Mainstream, maintained libraries are preferred.

## Decision

* Python 3.11 (`.python-version`, `requires-python = ">=3.11"`, Ruff target `py311`) for services, models and the agent runtime, with Microsoft Agent Framework (`agent-framework-core`) as the agent library (ADR 0002).
* FastAPI for the API in `src/finguard/api/app.py`, and Pydantic v2 for the domain model, tool arguments, profiles, playbooks and persisted cases. Models forbid extra fields, and a case round-trips through JSON.
* uv for environments, builds (`uv_build`) and the lock workflow, Ruff for linting and formatting (line length 100), and pytest with `pytest-cov` and `pytest-mock` (markers `contract`, `e2e`, `llm` and `slow`).
* React and TypeScript for the case workspace UI in `ui/`, built against the HTTP API. CI builds it when `ui/package.json` exists.
* `deltalake` and `pyarrow` write and read Delta tables, so the same layout loads into a Fabric lakehouse and no Spark runtime is needed locally.
* NetworkX for the in-memory relationship graph, and an in-house Okapi BM25 index for policy retrieval. Retrieval is lexical and deterministic, with ties broken by passage ID.
* scikit-learn `GradientBoostingClassifier` for the risk model and SHAP `TreeExplainer` for reason codes.
* OpenTelemetry for tracing and metrics, httpx for the model client, click for the command line and PyYAML for profiles, playbooks and packs.

The `uv.lock` file is not committed. The bootstrap network blocked the public PyPI file hosts, so dependencies were resolved through an internal mirror, and a lock generated there would pin mirror URLs. `.gitignore` lists `uv.lock` and CI installs with `uv sync --all-groups --extra azure`. Generate the lock on a network with public PyPI access, commit it, then switch CI to `uv sync --locked`.

The Azure SDKs are an optional extra (`uv sync --extra azure`) so that the core installs and runs offline. The extra lists the Foundry client for Agent Framework, the Cosmos, Search, Monitor and Storage SDKs, `azure-identity` and PyJWT with its crypto backend (ADR 0001).

## Consequences

Positive:

* One language covers data, models, agent and API, and Pydantic models are the shared contract between them.
* Everything runs on a laptop with no cloud service.
* Delta tables and the port design keep the later move to Fabric and Azure services mechanical (ADR 0001).
* The CI workflow is set to fail on GPL or AGPL licensed runtime dependencies and to produce an SBOM.

Negative:

* Without a lock file, dependency versions float above the floors in `pyproject.toml`, so builds are not reproducible until the lock is committed.
* The data and ML stack (pandas, numpy, scikit-learn, SHAP, pyarrow, deltalake) is a large install for a small proof of concept.
* NetworkX and BM25 are in-memory and single-process. A production graph or corpus needs the Azure targets.
* The UI needs a separate Node toolchain, and the runner depends on Agent Framework function-invocation behaviour that tests exercise through the offline client only (ADR 0002).

## Alternatives considered

* Flask or Django instead of FastAPI. FastAPI validates requests with Pydantic and publishes the OpenAPI schema that the UI builds against.
* dataclasses or attrs instead of Pydantic. Pydantic supplies validation and the JSON schema that the tools expose to the agent.
* pip, requirements files or Poetry, Black, flake8 and isort. uv and Ruff each replace several tools.
* Spark, plain Parquet, a graph database or embedding-based search. Each needs a service or a model that is not available locally. Delta tables, NetworkX and BM25 run in-process, and the Azure targets are mapped.
* XGBoost or LightGBM. SHAP supports them, but scikit-learn avoids another native dependency at this data size.

## Verification

* `pyproject.toml`: dependency floors, `requires-python`, the uv build backend, and the Ruff and pytest configuration.
* `.python-version`, `.gitignore` and `README.md`: the Python version, the `uv.lock` entry and the lock note.
* `.github/workflows/ci.yml`: Ruff checks, pytest with coverage, the conditional UI build, the licence check and the SBOM.
* `src/finguard/synthetic/lakehouse.py`, `src/finguard/adapters/local/graph.py`, `src/finguard/adapters/local/knowledge.py` and `src/finguard/signals/model.py`: Delta tables, NetworkX, BM25 and gradient boosting with SHAP.
* `tests/unit/test_lakehouse.py`, `tests/unit/test_knowledge.py`, `tests/unit/test_signals.py` and `tests/unit/test_api.py`: the storage, retrieval, model and API behaviour built on these choices.
