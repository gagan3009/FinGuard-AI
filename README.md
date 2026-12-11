---
title: FinGuard AI
description: Reusable BFSI accelerator that turns financial-crime alerts into evidence-backed, analyst-validated cases.
---

## What this is

FinGuard AI is a proof of concept and reusable accelerator for financial-crime investigation. Detection platforms already generate alerts. FinGuard AI assembles the case: risk indicators, relationship graph, applicable policy evidence and a source-attributed narrative. An accountable analyst reviews the case and decides to approve, escalate or close it.

The platform curates evidence. The analyst owns the decision. No decision is taken autonomously.

The first workflow is a suspected money-mule network, built entirely on synthetic data.

## Status

The proof of concept runs end to end on synthetic data and is tested without any cloud access.

| Area                          | State                                                                              |
|-------------------------------|------------------------------------------------------------------------------------|
| Alert to audited decision     | Working and tested end to end (CLI and API)                                        |
| Controls and red-team suite   | Working; every attack in the scorecard is blocked (see the controls matrix)        |
| Evaluation scorecard          | Working; SME-dependent KPIs report not measured instead of an estimate             |
| Second typology               | Working as data files only (`structuring-review` playbook and policy pack)         |
| Agent Framework orchestration | Working with an offline stand-in for the model; no language model has been run yet |
| Case workspace UI             | Working locally with development sign-in; no Entra sign-in yet (see the deployment guide) |
| Azure adapters               | All ten written and tested against fakes; not validated against live Azure services |
| Infrastructure as code        | Bicep and azd templates compile and lint; never deployed to a subscription          |

The [Azure deployment guide](docs/deployment/azure-deployment.md) lays out the phased move to Azure and the resources each phase needs. The [readiness checklist](docs/guides/readiness-and-scale-out.md) lists what blocks each gate and what scale-out needs.

## Quickstart

Prerequisites: [uv](https://docs.astral.sh/uv/) and Python 3.11 (uv installs it when missing). Node 22 for the UI.

```powershell
uv sync
uv run pytest
uv run finguard demo
uv run finguard eval run --shifted-data data/synthetic/shifted --out artifacts
uv run finguard serve --port 8000
```

`finguard demo` generates the synthetic datasets, trains the risk model, investigates three showcase alerts and records one analyst decision. `finguard eval run` writes `artifacts/scorecard.json` and `artifacts/scorecard.md`.

For the UI, run `npm install` and `npm run dev` in `ui/`. The dev server proxies `/api` to port 8000. A production build (`npm run build`) lands in `ui/dist`, which the API serves.

> [!NOTE]
> `uv run` holds a lock on the environment for as long as it runs. While `uv run finguard serve` is up, other `uv run` commands wait. Start the server with `.venv/Scripts/python -m finguard.cli serve` (Windows) or `.venv/bin/python -m finguard.cli serve` instead, and keep `uv run` for the short commands.

> [!NOTE]
> `uv.lock` is not committed yet. This repository was bootstrapped on a network where public PyPI file hosts were blocked, so a lock generated there would pin internal mirror URLs. Generate and commit the lock from a network with public PyPI access, then switch CI to `uv sync --locked`.

## Commands

| Command                    | Purpose                                                          |
|----------------------------|------------------------------------------------------------------|
| `finguard demo`            | Prepare data and model, investigate the showcase alerts          |
| `finguard generate`        | Generate a synthetic dataset (standard, shifted, adversarial)    |
| `finguard train-model`     | Train the risk model and write a hash-verified artifact          |
| `finguard investigate`     | Run a playbook for one alert and print the case                  |
| `finguard decide`          | Record an analyst disposition                                    |
| `finguard verify-audit`    | Verify the tamper-evident audit chain                            |
| `finguard playbook seal`   | Seal a playbook after an approved edit                           |
| `finguard playbook verify` | Check a playbook against its integrity hash                      |
| `finguard guard-check`     | Scan files for real-looking personal data                        |
| `finguard eval run`        | Score the runtime against the thresholds and attack the controls |
| `finguard serve`           | Serve the API and the built UI                                   |

## Repository layout

```text
src/finguard/     application code (domain, adapters, agent, evidence, controls, api, evals)
playbooks/        approved, sealed investigation playbooks (versioned YAML)
packs/policy/     policy and typology packs (neutral pack, overlay example, structuring stub)
configs/          client profiles and evaluation thresholds
ui/               React and TypeScript case workspace
infra/            Bicep modules and azd template
docker/           container image for the API and UI
docs/             architecture, ADRs, security, evaluation, guides, deployment
tests/            unit, contract and end-to-end tests
```

## Documentation

* [Architecture overview](docs/architecture/overview.md) and the [decision records](docs/adr/README.md)
* [Controls matrix](docs/security/controls-matrix.md) and [threat model](docs/security/threat-model.md)
* [Evaluation guide](docs/evaluation/evaluation-guide.md) and the [SME protocol](docs/evaluation/sme-protocol.md)
* [Add a typology or a client](docs/guides/new-typology-and-client.md)
* [Demo script](docs/guides/demo-script.md) and the [readiness checklist](docs/guides/readiness-and-scale-out.md)
* [Azure adapters](docs/architecture/azure-adapters.md) and [Azure deployment](docs/deployment/azure-deployment.md)

## Principles

* Models score risk. The agent assembles evidence and never invents risk.
* Every claim cites evidence, or it is removed and logged.
* Only an authenticated human analyst can set a case disposition.
* Data is synthetic first. The data guard refuses anything else.
* The same inputs produce the same case draft with the deterministic composer.
