# FinGuard AI case workspace

The analyst-facing UI for FinGuard AI. It is a React 18 and TypeScript single-page app built with Vite. It talks only to the FinGuard HTTP API and works on synthetic data.

The UI never decides anything on its own. It shows what FinGuard gathered and verified, and gives a human analyst the controls to record a decision. The backend enforces every rule the UI shows; the UI is not a security boundary.

## Run it

You need Node 22 or later and the API running on port 8000.

```powershell
# terminal 1, repository root
.venv\Scripts\python -m finguard.cli demo
.venv\Scripts\python -m finguard.cli serve --port 8000

# terminal 2
cd ui
npm install
npm run dev        # http://localhost:5173, proxies /api and /health to port 8000
```

To serve the UI from the API on one port, build it and start the API from the repository root:

```powershell
cd ui; npm run build; cd ..
.venv\Scripts\python -m finguard.cli serve --port 8000   # serves ui/dist at http://127.0.0.1:8000
```

`FINGUARD_UI_DIST` points the API at a different build folder. Sign-in uses the development users the API lists, so it only works in the `dev` environment.

## Scripts

| Command             | What it does                                         |
|---------------------|------------------------------------------------------|
| `npm run dev`       | Vite dev server with the API proxy                   |
| `npm run build`     | Type-checks, then builds to `dist/`                  |
| `npm run typecheck` | Type-checks only                                     |
| `npm test`          | Runs the Vitest and Testing Library suite (jsdom)    |

## What is on each screen

| Route               | Screen                                                                                          |
|---------------------|-------------------------------------------------------------------------------------------------|
| `/signin`           | Development users, each with its role and what it can do                                        |
| `/alerts`           | Alert queue with status filter, search and sort; opening an alert investigates it if needed     |
| `/cases/:caseId`    | Case workspace: overview, signals, network, evidence, policy, run trace and audit trail          |
| `/scorecard`        | Evaluation scorecard from the last `finguard eval run`                                          |

The case workspace shows the advisory recommendation with each criterion and its evidence, the verified narrative (every claim with its citations, and a list of claims the verifier removed), the network diagram with an equivalent set of tables, the full run trace including refused tool calls, and the hash-chained audit trail. Citations open the cited evidence in a drawer. The side column holds the decision form, an at-a-glance summary and report downloads (Markdown, HTML and JSON).

## Behaviours that carry the controls

- **A human decides.** The decision form appears only for a human with the analyst role. Nothing is preselected, a rationale of at least 10 characters is required, and the choice is confirmed before it is sent. A choice that differs from the advisory is labelled an override. Auditors and service principals see the case read-only.
- **A failed write is never shown as success.** A 503 from the audit store says the decision was not recorded. A 409 says the case changed, offers a reload, and does not claim the decision went through.
- **Unknown is not "not met".** A criterion whose evidence was not collected is shown as not evaluated, with a warning that missing data is not evidence of low risk.
- **Not measured is not zero.** The scorecard shows NOT MEASURED for a KPI with no measurement, whatever its status says.
- **Untrusted text stays inert.** Memos, device labels, payee names and policy text are rendered as plain text by React. Nothing uses `dangerouslySetInnerHTML`. Evidence carrying an injection flag says so.
- **The data origin is always visible.** A badge states synthetic, non-synthetic or unknown, and another states whether the audit chain verified. A failed verification shows a banner on every screen.
- **SME sessions are timed in the app.** An analyst starts and stops a timer on a case. The marks are saved on the case with the session mode (with FinGuard or baseline) and feed the faster-handling KPI. Baseline mode hides FinGuard's evidence and the decision panel and offers one siloed lookup per source system, so the comparison is like for like.
- **The token lives in `sessionStorage`**, so it ends with the browser tab, and a 401 signs the user out.

## Accessibility

The UI is built to WCAG 2.2 AA: semantic landmarks and headings, a skip link, focus moved to the page on navigation, ARIA tabs with arrow-key support, a visible focus style, state shown as text and a glyph as well as colour, node types in the network diagram told apart by shape as well as colour, tables as an alternative to the diagram, and a forced-colours style. Nothing here has been tested with a screen reader or audited by an accessibility specialist.

## What was verified

Verified on 2026-12-10 against the API running the scripted orchestrator on synthetic data:

- `npm run typecheck`, `npm run build` and `npm test` pass (6 test files, 34 tests).
- A mutation check: weakening the human-only rule in `lib/decision.ts` makes three of those tests fail, so they do guard it.
- In a Chromium browser: sign-in and session restore after a reload; the alert queue; investigate-on-open for an alert with no case; the case workspace for a mule case and a look-alike; the network diagram (31 nodes, 56 links); the evidence drawer and its focus handling; the audit trail; a decision recorded as an override, after which the audit badge went from 10 to 11 events; an SME timing session, with both marks confirmed on the server; baseline mode with KYC and policy lookups.

## What was not verified

- Screen readers, keyboard-only use end to end, Firefox, Safari, touch devices and narrow screens.
- A scripted browser test in CI. The tests here are component and unit tests; the live checks above were done by hand.
- Large networks. The diagram has no pan or zoom and was only looked at with up to 31 nodes.
- Sign-in with a real identity provider. The Entra ID path is an API concern and is not exercised here.

## Layout

```text
src/
  api/          typed client and types that mirror the backend contract
  auth/         session and system-status contexts
  components/   panels for the case workspace, badges, tabs and shared primitives
  lib/          formatting, labels, the graph layout and the decision rules
  pages/        the routed screens
  test/         test setup and fixtures
```
