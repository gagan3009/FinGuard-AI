---
title: Azure deployment guide
description: The phased path from the local FinGuard AI build to Azure, the resources each phase needs, how to deploy the template, and what has and has not been verified
author: FinGuard AI team
ms.date: 2026-12-11
ms.topic: how-to
keywords:
  - Azure
  - deployment
  - Container Apps
  - Bicep
  - azd
---

## Status

Phase 1 was deployed on 2026-12-11 to a sandbox: resource group `rg-finguard-sbx` in Central India, in the Visual Studio Enterprise subscription of the person who ran it. The API works end to end with a real Microsoft Entra token: it resolved the signed-in person to a human analyst, created a case in Cosmos DB, recorded a human decision, refused a second decision with HTTP 409, and wrote four audit events that verified as an intact hash chain when read back from Log Analytics. `az bicep lint`, ARM validation, the Python adapters (against fakes) and the profile tests also pass.

Two things are not done. The case workspace signs in with development tokens only, and the Azure profiles switch those off, so nobody can sign in through the browser until Phase 1b is built. And only the platform ran: the Phase 2 and Phase 3 adapters have never touched a live service.

Deploying it found three defects that compiling, linting and fakes had not. They are fixed, and the details are under [What the first deployment found](#what-the-first-deployment-found).

One gap blocks real use of a Phase 1 deployment. The case workspace signs in with development tokens only, and the Azure profiles switch those off. The API accepts Microsoft Entra tokens, so you can call it with `curl` and a token, but nobody can sign in through the browser until Phase 1b is built.

## Phases

Each phase ends with something you can check. Do not start the next one until the exit check passes.

| Phase | What moves to Azure                                                                       | Status          | Exit check                                                                                         |
|-------|-------------------------------------------------------------------------------------------|-----------------|----------------------------------------------------------------------------------------------------|
| 0     | Nothing. Everything runs locally on synthetic data                                        | Done            | `finguard eval run --strict` passes                                                                |
| 1     | The platform: container host, case store, identity, audit log, telemetry                  | Deployed to a sandbox; API verified end to end | The app starts in Azure, `/health` answers, an Entra token creates a case, and the audit chain verifies |
| 1b    | The browser sign-in: Microsoft Entra ID with the authorization code flow and PKCE         | Not built       | An analyst signs in through the workspace and decides a case                                       |
| 2     | The data plane: policy search, then the risk model endpoint, then the lakehouse and graph | Built, untested | The scorecard from the Azure adapters matches the local one on the same dataset                    |
| 3     | The language model and agent orchestration through a Foundry project                      | Built, untested | An evaluation with a real model meets the thresholds                                               |
| 4     | Pilot hardening: private networking, an external audit anchor, scale-out                  | Not built       | Decided by the sponsor and the security reviewer                                                   |

Phase 1 keeps the data plane inside the container. The image bakes in the synthetic dataset and the risk model, and the profile `configs/azure-core.yaml` selects the local adapters for them, so Phase 1 needs no Microsoft Fabric, Azure Machine Learning, Azure AI Search or Foundry. `configs/azure.yaml` is the full Azure profile for Phases 2 and 3.

## Resources by phase

The template creates everything marked "Template". Everything marked "You provide" must exist before the phase starts. All sizes are the template defaults for a synthetic-data sandbox.

### Phase 1: platform

| Resource                       | Type                                              | Size or tier                                   | Source   | Purpose                                                                  |
|--------------------------------|---------------------------------------------------|------------------------------------------------|----------|--------------------------------------------------------------------------|
| Resource group                 | `Microsoft.Resources/resourceGroups`              | n/a                                            | You provide | Holds everything the template creates                                  |
| User-assigned managed identity | `Microsoft.ManagedIdentity/userAssignedIdentities` | n/a                                           | Template | The one identity the app uses for every Azure call                       |
| Container registry             | `Microsoft.ContainerRegistry/registries`          | Basic, admin user off                          | Template | Holds the image. The identity has AcrPull                                |
| Container Apps environment     | `Microsoft.App/managedEnvironments`               | Consumption                                    | Template | Hosts the app                                                            |
| Container app                  | `Microsoft.App/containerApps`                     | 1 CPU, 2 GiB, exactly one replica              | Template | The API and the case workspace on port 8000                              |
| Cosmos DB account              | `Microsoft.DocumentDB/databaseAccounts`           | NoSQL, autoscale up to 1000 RU/s, local auth off | Template | The case store. Database `finguard`, container `cases`, partition key `/id` |
| Log Analytics workspace        | `Microsoft.OperationalInsights/workspaces`        | PerGB2018, 30 days                             | Template | Holds the audit table and the platform logs                              |
| Audit table                    | Custom table `FinGuardAudit_CL`                   | 365 days by default                            | Template | The tamper-evident audit log                                             |
| Data collection endpoint       | `Microsoft.Insights/dataCollectionEndpoints`      | n/a                                            | Template | Where the app sends audit events                                         |
| Data collection rule           | `Microsoft.Insights/dataCollectionRules`          | Stream `Custom-FinGuardAudit_CL`               | Template | Routes audit events to the table                                         |
| Application Insights           | `Microsoft.Insights/components`                   | Workspace-based, local auth off                | Template | Traces and metrics                                                       |
| App registration               | Microsoft Entra ID                                | App roles `FinGuard.Analyst`, `FinGuard.Auditor`, `FinGuard.Agent` | You provide | Issues the tokens the API accepts                       |

### Added in Phase 2

| Resource                    | Type                                       | Size or tier                           | Source      | Purpose                                                           |
|-----------------------------|--------------------------------------------|----------------------------------------|-------------|-------------------------------------------------------------------|
| Azure AI Search             | `Microsoft.Search/searchServices`          | Basic, key auth off                    | Template, with `deploySearch=true` | Policy passage search. The index is published with `finguard azure index-policy` |
| Azure Machine Learning online endpoint | `Microsoft.MachineLearningServices` | A managed endpoint on a VM size you choose | You provide | Scores the mule-risk model with `scripts/azureml_score.py`        |
| Fabric capacity and workspace | Microsoft Fabric                         | The smallest capacity that runs your workload | You provide | Holds the lakehouse tables and the graph model                  |
| Fabric lakehouse            | Microsoft Fabric                           | n/a                                    | You provide | The synthetic Delta tables and `Files/finguard/manifest.json`     |
| Fabric graph model          | Microsoft Fabric (preview)                 | n/a                                    | You provide | Answers the named GQL queries                                     |

The Search service is the only Phase 2 resource the template creates. Fabric and Azure Machine Learning are prerequisites you create, and nothing in this repository creates them or loads data into them. The graph adapter targets a preview API and a graph model nobody has built yet, so it is the riskiest part of Phase 2. Do the Search step first, then the model endpoint, then Fabric, and stop at any step you do not need.

### Added in Phase 3

| Resource                | Type                              | Size or tier                           | Source      | Purpose                                                       |
|-------------------------|-----------------------------------|----------------------------------------|-------------|---------------------------------------------------------------|
| Foundry project         | `Microsoft.CognitiveServices/accounts` and a project | n/a                  | You provide | The endpoint the model and the agent runner call              |
| Model deployment        | A deployment in that project      | A chat model you choose                | You provide | Composes the narrative and plans tool calls                   |

Outbound model usage is billed per token, so Phase 3 is the first phase whose cost grows with use.

## Roles the template assigns

Every grant is scoped to one resource, never to the resource group or the subscription.

| Role                              | Scope                        | Why                                                  |
|-----------------------------------|------------------------------|------------------------------------------------------|
| AcrPull                           | The registry                 | Pull the image                                       |
| Cosmos DB Built-in Data Contributor | The Cosmos account         | Read and write cases                                 |
| Monitoring Metrics Publisher      | The audit data collection rule | Send audit events to that rule only                |
| Log Analytics Reader              | The workspace                | Read the audit table back to verify the chain. It can read every table in the workspace |
| Monitoring Metrics Publisher      | The Application Insights component | Send telemetry with Entra ID instead of a key  |
| Search Index Data Reader          | The Search service           | Query the policy index (only when Search is deployed) |
| Foundry User                      | The Foundry account          | Optional. Set `foundryAccountResourceId` to have the template grant it |
| AzureML Data Scientist            | One online endpoint          | Optional. Set `mlEndpointResourceId` to have the template grant it |

Fabric workspace access cannot be granted from Bicep. Add the managed identity to the Fabric workspace yourself, with the narrowest role that can read the lakehouse and run graph queries.

## Prerequisites

* An Azure subscription where you can create resources and role assignments. The template assigns roles, so the deploying account needs Owner, or Contributor plus User Access Administrator (or Role Based Access Control Administrator) on the resource group.
* These resource providers registered: `Microsoft.App`, `Microsoft.ContainerRegistry`, `Microsoft.DocumentDB`, `Microsoft.OperationalInsights`, `Microsoft.Insights` and `Microsoft.ManagedIdentity`. Add `Microsoft.Search`, `Microsoft.MachineLearningServices`, `Microsoft.Fabric` and `Microsoft.CognitiveServices` for the later phases.
* The Azure CLI and the Azure Developer CLI (`azd`). Bicep comes with the Azure CLI.
* One region that offers Container Apps, Cosmos DB and, later, your Foundry model and Fabric capacity. Choose it once. Moving regions later means redeploying.
* Permission to create an app registration in your Microsoft Entra tenant, or a tenant administrator who will do it.

## Register the API in Microsoft Entra ID

1. Create an app registration for the API. Under Expose an API, set an Application ID URI.
2. In the manifest, set `accessTokenAcceptedVersion` to `2`.
3. Add three app roles whose values are `FinGuard.Analyst`, `FinGuard.Auditor` and `FinGuard.Agent`. Allow users and groups for the first two. Allow applications for the agent role.
4. In the matching enterprise application, require assignment and assign people to roles. A token with none of the three roles is refused, and an app-only token is always treated as a service, never as a human.
5. Decode a token you obtained for the API and copy its `aud` claim. That exact value is the `entraAudience` parameter. For version 2 tokens it is the application (client) ID, and for version 1 tokens it is the Application ID URI. The adapter compares it for equality, so a mismatch refuses every request.

Only a person with the analyst role can record a decision. That rule lives in the API and holds whatever the sign-in screen does.

## Deploy Phase 1

These commands have not been run. Treat the first run as a test.

```powershell
azd env new finguard-sbx
azd env set AZURE_LOCATION <region>
azd env set AZURE_SUBSCRIPTION_ID <subscription id>
azd env set FINGUARD_ENTRA_AUDIENCE <the aud value from the previous section>
azd provision
azd deploy
```

* `azd provision` creates the resources and starts the app on a placeholder image. It deploys `infra/main.bicep` with `infra/main.parameters.json`.
* `azd deploy` builds the image in Azure Container Registry from `docker/Dockerfile` (`remoteBuild` is on, so no local Docker is needed) and updates the app. The build generates the synthetic dataset and trains the risk model, which takes a few minutes.
* The container app starts with `FINGUARD_PROFILE=configs/azure-core.yaml`. The profile loader refuses to start when a setting its adapters need is missing, so a wrong or empty value fails at startup with the setting named.

### Parameters

| Parameter                | Default                      | Meaning                                                                          |
|--------------------------|------------------------------|----------------------------------------------------------------------------------|
| `entraAudience`          | none, required               | The `aud` value the API requires                                                 |
| `profileFile`            | `configs/azure-core.yaml`    | `configs/azure.yaml` selects the full Azure profile                              |
| `deploySearch`           | `false`                      | Creates Azure AI Search                                                          |
| `foundryEndpoint`, `foundryModelDeployment` | empty     | Phase 3                                                                          |
| `fabricWorkspaceId`, `fabricLakehouseId`, `fabricGraphId`, `mlScoringUri` | empty | Phase 2                                              |
| `ingressAllowedCidrs`    | empty, open to the internet  | Set it to your office or VPN ranges                                              |
| `publicNetworkAccess`    | `Enabled`                    | Access is Entra ID only either way. `Disabled` needs private endpoints this template does not create |
| `auditRetentionInDays`   | 365                          | Set it from your audit retention policy                                          |

## Verify Phase 1

1. `GET https://<app url>/health` returns `{"status":"ok"}`. Outside the dev environment it says nothing more.
2. With a token for the API, `GET /api/status` shows the environment, that the data is synthetic and the audit state.
3. `POST /api/cases` with a synthetic alert id creates a case, and `POST /api/cases/<id>/decision` records a decision. The decision fails with HTTP 403 for a token without the analyst role.
4. `GET /api/audit/verify` reports the chain valid.
5. Query `FinGuardAudit_CL | order by Seq asc` in the Log Analytics workspace. Allow up to an hour or two for the first events. In the first deployment, rows of one burst became queryable between seconds and 61 minutes after the app wrote them, and not in the order they were written. Until they are visible the app reports them as pending ingestion without calling the chain broken, and it reports an event as lost only after six hours. If rows are still missing after that, read the `DCRLogErrors` table in the same workspace, which the template turns on for the audit rule.
6. In the Cosmos DB Data Explorer, find the case document. Local keys are off, so your own account needs the Cosmos DB data role before the portal can read it.

## Constraints to know before you deploy

* **One replica.** The audit hash chain has one writer. A second replica, or a scale-out during a rollout, would fork the chain. The template pins `minReplicas` and `maxReplicas` to 1. Scaling out needs a different audit design (see `docs/guides/readiness-and-scale-out.md`).
* **The audit log is append-only, not immutable.** Log Analytics does not offer write-once storage. Removing the newest events after a restart, or rewriting the table and recomputing every hash, still verifies as a valid prefix. Closing that gap needs the head hash anchored outside the workspace, which is Phase 4.
* **Public endpoints by default.** The container app is reachable from the internet unless you set `ingressAllowedCidrs`, and the data services are reachable over the public network with Entra ID as the only way in. There is no virtual network and no private endpoint.
* **Synthetic data only.** The data guard refuses to start the app on a source that does not declare itself synthetic, and the template tags every resource `dataClassification: synthetic-only`. Real data needs a different design review, not a different parameter.
* **Audit events become visible late and out of order.** A write is accepted at once, and the row can appear in the table seconds or an hour later. Do not restart or redeploy the app while recent events are still invisible: a new process reads its starting position from the table, would start from a stale head, and would reuse sequence numbers. The sink detects the fork afterwards as a duplicate sequence number, but nothing prevents it. Check that `FinGuardAudit_CL` shows the newest event before you deploy. Holding the head in Cosmos DB instead would remove the hazard, and is not built.
* **Audit payload numbers.** A whole-number float in an audit payload is stored as an integer, so the hash survives a round trip through the workspace. Such payloads hash differently from the local log.

## What the first deployment found

Deploying to a real subscription found four problems that the compile, the lint, the ARM preview and the fakes had all passed.

| Found                                                                                  | Cause                                                                                                  | Fix                                                                                          |
|----------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------|
| The deployment failed with "The sequencer action cannot depend on itself"              | The container app module read its own current image through an `existing` reference to itself          | A separate `current-image` module reads the image; a test and live ARM validation guard it    |
| The audit chain reported a "sequence gap" while the service was still ingesting       | The service made later rows of one burst visible before earlier ones, and the fakes could only hide the newest rows | `verify()` treats events it still holds, and holes younger than the grace period, as pending; the fakes can now hide any rows |
| The one-hour limit for "an event never arrived" was too short                          | Rows of the first burst became visible after 61 minutes                                                | The grace period is six hours and is derived from a measured value, not a guess              |
| Nothing explained a delay in the audit table                                           | Rows dropped after acceptance leave no trace unless the rule's error log is on                         | The template turns on the `LogErrors` diagnostic setting of the audit rule                   |

Two other things are worth knowing. `azd provision --preview` and `az bicep lint` do not catch a template that fails only when a nested module is validated, so run `az deployment group validate` against the module as well. And a few Azure CLI commands, such as `az monitor log-analytics query` and `az monitor data-collection`, try to install a preview extension and stop to ask, so use the Azure SDK or `az rest` in scripts.

## Verified and not verified

Verified against live Azure, on the first deployment:

* The template deploys, and deploys again with the app already present without resetting its image.
* The app starts, answers `/health`, and refuses an unauthenticated API call with HTTP 401.
* The Entra identity adapter accepted a real token as a human analyst with the analyst role and refused a wrong audience, a wrong tenant and a tampered signature. The Microsoft signing keys were fetched live.
* A case was created, decided by a human, refused a second decision, and read back from Cosmos DB with its revision counting up. The result was identical to the local run: the same case, the same recommendation and 28 verified claims.
* The audit events reached Log Analytics through the data collection rule, and the stored rows verified as an intact chain, which also confirmed that the dynamic payloads and the microsecond timestamps survive the round trip.
* A redeploy (new revision, new process) with all earlier audit events visible in the table. The new process read the head from the table, carried on with the next sequence number, and the chain still verified. A second case then ran end to end on the fixed audit adapter.
* The role assignments the app relies on worked as designed: registry pull, Cosmos DB data access, audit ingestion and audit read-back. The Application Insights publisher role and the telemetry export have not been confirmed. The managed identity was the only credential in use, and the services have local key access switched off.

Verified locally:

* The template compiles and lints without warnings.
* The Phase 1 and full profiles load, select the adapters listed above, and keep the synthetic guard on and the development sign-in off.
* The environment variables the template sets are a superset of what each profile needs, and no secret literal appears under `infra/`.
* With fakes in place of the Azure services, the Phase 1 profile builds a runtime that creates a case, records a human decision and verifies the audit chain.

Not verified:

* Browser sign-in, because it is not built.
* A restart of the app while its newest audit events are still invisible in the table. That is the head hazard described above; only the safe case (every event visible) was run.
* Behaviour under load, with several analysts at once, or over days.
* The Application Insights export, and the Cosmos error mapping under throttling or an outage.
* The Foundry client against a live project, and the three Phase 2 services behind the data adapters.
* Reproducible runs with a real model. The record and replay layer of ADR 0011 wraps the OpenAI-compatible provider only. The Foundry provider is not wrapped by it, so a Phase 3 evaluation is not yet repeatable byte for byte.
* Cost. Check the Azure pricing calculator for your region. The largest cost drivers are the Fabric capacity and the Machine Learning endpoint (both run whether or not anyone uses the app), then Azure AI Search, then Cosmos DB, with model tokens added in Phase 3.

## Teardown

`azd down` deletes the resource group and everything in it. Cosmos DB and Log Analytics keep soft-deleted copies for a while, and a workspace with the same name cannot be recreated until it is purged. Run `azd down --purge` to purge them.
