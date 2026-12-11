"""FastAPI application for the case workspace.

Authentication goes through the IdentityProvider port. Authorization and the human decision
gate are enforced in the service layer, not here, so every client gets the same guarantees.

This module deliberately avoids postponed annotation evaluation: FastAPI must resolve the
function-local dependency alias used in the route signatures.
"""

import json
import os
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from pydantic import ValidationError as PydanticValidationError

from finguard import __version__
from finguard.adapters.local.identity import MockIdentityProvider
from finguard.config.factory import Runtime
from finguard.domain.models import (
    Alert,
    AuditEvent,
    Case,
    CaseStatus,
    Decision,
    DispositionAction,
    Principal,
    RecommendedAction,
    Role,
    VerificationResult,
)
from finguard.errors import (
    AuditError,
    AuthenticationError,
    AuthorizationError,
    CaseStoreError,
    ConflictError,
    DecisionValidationError,
    FinGuardError,
    InvalidTransitionError,
    NotFoundError,
    ToolNotAllowedError,
)
from finguard.evidence.report import render_html, render_markdown

IDENTIFIER_PATTERN = r"^[A-Za-z0-9_.:-]{1,64}$"
BASELINE_TOOLS = {
    "kyc": "get_customer_profile",
    "transactions": "summarize_transactions",
    "devices": "get_device_links",
    "network": "get_graph_neighborhood",
    "policy": "retrieve_policy",
}
DEFAULT_CORS = "http://localhost:5173,http://127.0.0.1:5173"
# The exported report is static markup with one inline style block: it needs no script or network.
REPORT_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'none'"
)


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateCaseRequest(_Model):
    alert_id: str = Field(pattern=IDENTIFIER_PATTERN)


class DecisionRequest(_Model):
    action: DispositionAction
    rationale: str = Field(min_length=1, max_length=2000)


class TimingRequest(_Model):
    name: Literal["case_opened", "context_complete"]
    mode: Literal["poc", "baseline"] = "poc"


class DevTokenRequest(_Model):
    user: str = Field(pattern=IDENTIFIER_PATTERN)


class AlertSummary(_Model):
    alert: Alert
    case_id: str | None = None
    case_status: CaseStatus | None = None
    recommended_action: RecommendedAction | None = None
    decision: DispositionAction | None = None


class CaseSummary(_Model):
    case_id: str
    alert_id: str
    account_id: str
    status: CaseStatus
    created_at: datetime
    recommended_action: RecommendedAction | None = None
    criteria_met: int | None = None
    criteria_total: int | None = None
    claims_accepted: int | None = None
    claims_removed: int | None = None
    decision: DispositionAction | None = None


class HealthResponse(_Model):
    """Liveness only outside dev. The full status is served to authenticated readers."""

    status: str
    version: str | None = None
    environment: str | None = None
    client: str | None = None
    synthetic: bool | None = None
    orchestrator: str | None = None
    model_provider: str | None = None
    audit_valid: bool | None = None


class BaselineResponse(_Model):
    system: str
    records: list[dict[str, Any]]


def _summary(case: Case) -> CaseSummary:
    rec, report = case.recommendation, case.narrative.report if case.narrative else None
    return CaseSummary(
        case_id=case.case_id,
        alert_id=case.alert_id,
        account_id=case.account_id,
        status=case.status,
        created_at=case.created_at,
        recommended_action=rec.action if rec else None,
        criteria_met=rec.criteria_met if rec else None,
        criteria_total=rec.criteria_total if rec else None,
        claims_accepted=report.accepted_claims if report else None,
        claims_removed=report.removed_claims if report else None,
        decision=case.decision.action if case.decision else None,
    )


def create_app(runtime: Runtime) -> FastAPI:
    app = FastAPI(title="FinGuard AI case workspace API", version=__version__)
    service = runtime.service
    is_dev = runtime.profile.environment == "dev"

    if is_dev:
        origins = os.environ.get("FINGUARD_CORS_ORIGINS", DEFAULT_CORS).split(",")
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[o.strip() for o in origins if o.strip()],
            allow_methods=["GET", "POST"],
            allow_headers=["Authorization", "Content-Type"],
        )

    @app.middleware("http")
    async def security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        if request.url.path.startswith("/api"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def error(status: int, exc: Exception) -> JSONResponse:
        return JSONResponse(status_code=status, content={"detail": str(exc)})

    @app.exception_handler(AuthenticationError)
    async def _auth(_: Request, exc: AuthenticationError) -> JSONResponse:
        return error(401, exc)

    @app.exception_handler(AuthorizationError)
    async def _forbidden(_: Request, exc: AuthorizationError) -> JSONResponse:
        return error(403, exc)

    @app.exception_handler(NotFoundError)
    async def _missing(_: Request, exc: NotFoundError) -> JSONResponse:
        return error(404, exc)

    @app.exception_handler(InvalidTransitionError)
    async def _conflict(_: Request, exc: InvalidTransitionError) -> JSONResponse:
        return error(409, exc)

    @app.exception_handler(ConflictError)
    async def _concurrent(_: Request, exc: ConflictError) -> JSONResponse:
        return error(409, exc)

    @app.exception_handler(AuditError)
    async def _audit_unavailable(_: Request, exc: AuditError) -> JSONResponse:
        return error(503, exc)

    @app.exception_handler(CaseStoreError)
    async def _store_unavailable(_: Request, exc: CaseStoreError) -> JSONResponse:
        return error(503, exc)

    @app.exception_handler(DecisionValidationError)
    async def _invalid(_: Request, exc: DecisionValidationError) -> JSONResponse:
        return error(422, exc)

    @app.exception_handler(ToolNotAllowedError)
    async def _tool(_: Request, exc: ToolNotAllowedError) -> JSONResponse:
        return error(400, exc)

    @app.exception_handler(FinGuardError)
    async def _generic(_: Request, exc: FinGuardError) -> JSONResponse:
        return error(400, exc)

    def current_principal(authorization: Annotated[str | None, Header()] = None) -> Principal:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise AuthenticationError("Missing bearer token")
        return runtime.identity.authenticate(authorization[7:].strip())

    Auth = Annotated[Principal, Depends(current_principal)]  # noqa: N806

    def full_status() -> HealthResponse:
        return HealthResponse(
            status="ok",
            version=__version__,
            environment=runtime.profile.environment,
            client=runtime.profile.client,
            synthetic=bool(getattr(runtime.source, "synthetic", False)),
            orchestrator=runtime.runner.name,
            model_provider=runtime.model.name,
            audit_valid=runtime.audit.verify().valid,
        )

    @app.get("/health", response_model=HealthResponse, response_model_exclude_none=True)
    def health() -> HealthResponse:
        # Unauthenticated, so outside dev it reveals nothing about the deployment and does not
        # re-read the audit log on every probe.
        return full_status() if is_dev else HealthResponse(status="ok")

    @app.get("/api/status", response_model=HealthResponse)
    def status(principal: Auth) -> HealthResponse:
        if not ({Role.ANALYST, Role.AUDITOR, Role.AGENT} & set(principal.roles)):
            raise AuthorizationError("Role not permitted to read the status")
        return full_status()

    @app.get("/api/auth/dev-users", response_model=list[Principal])
    def dev_users() -> list[Principal]:
        identity = runtime.identity
        if not (is_dev and isinstance(identity, MockIdentityProvider)):
            raise HTTPException(status_code=404, detail="Not found")
        return identity.users()

    @app.post("/api/auth/dev-token")
    def dev_token(body: DevTokenRequest) -> dict[str, Any]:
        identity = runtime.identity
        if not (is_dev and isinstance(identity, MockIdentityProvider)):
            raise HTTPException(status_code=404, detail="Not found")
        token = identity.token_for(body.user)
        return {"token": token, "principal": identity.authenticate(token).model_dump(mode="json")}

    @app.get("/api/me", response_model=Principal)
    def me(principal: Auth) -> Principal:
        return principal

    @app.get("/api/alerts", response_model=list[AlertSummary])
    def list_alerts(principal: Auth) -> list[AlertSummary]:
        out = []
        for alert, case in service.list_alerts(principal):
            out.append(
                AlertSummary(
                    alert=alert,
                    case_id=case.case_id if case else None,
                    case_status=case.status if case else None,
                    recommended_action=case.recommendation.action
                    if case and case.recommendation
                    else None,
                    decision=case.decision.action if case and case.decision else None,
                )
            )
        return out

    @app.get("/api/alerts/{alert_id}", response_model=Alert)
    def get_alert(alert_id: str, principal: Auth) -> Alert:
        return service.get_alert(alert_id, principal)

    @app.post("/api/cases", response_model=Case, status_code=201)
    def create_case(body: CreateCaseRequest, principal: Auth) -> Case:
        return service.create_case(body.alert_id, principal)

    @app.get("/api/cases", response_model=list[CaseSummary])
    def list_cases(principal: Auth, status: CaseStatus | None = None) -> list[CaseSummary]:
        return [_summary(c) for c in service.list_cases(principal, status)]

    @app.get("/api/cases/{case_id}", response_model=Case)
    def get_case(case_id: str, principal: Auth) -> Case:
        return service.get_case(case_id, principal)

    @app.post("/api/cases/{case_id}/decision", response_model=Decision)
    def decide(case_id: str, body: DecisionRequest, principal: Auth) -> Decision:
        return service.decide(case_id, principal, body.action, body.rationale)

    @app.post("/api/cases/{case_id}/timing", status_code=204)
    def timing(case_id: str, body: TimingRequest, principal: Auth) -> Response:
        service.record_timing(case_id, principal, body.name, body.mode)
        return Response(status_code=204)

    @app.get("/api/cases/{case_id}/audit", response_model=list[AuditEvent])
    def case_audit(case_id: str, principal: Auth) -> list[AuditEvent]:
        service.get_case(case_id, principal)
        return service.audit_events(case_id, principal)

    @app.get("/api/cases/{case_id}/report")
    def report(
        case_id: str,
        principal: Auth,
        fmt: Annotated[Literal["md", "html", "json"], Query(alias="format")] = "md",
    ) -> Response:
        case = service.get_case(case_id, principal)
        events = service.audit_events(case_id, principal)
        if fmt == "html":
            return HTMLResponse(
                render_html(case, events), headers={"Content-Security-Policy": REPORT_CSP}
            )
        if fmt == "json":
            return JSONResponse(json.loads(case.model_dump_json()))
        return PlainTextResponse(render_markdown(case, events), media_type="text/markdown")

    @app.get("/api/audit/verify", response_model=VerificationResult)
    def verify_audit(principal: Auth) -> VerificationResult:
        return service.verify_audit(principal)

    @app.get("/api/baseline/{system}", response_model=BaselineResponse)
    def baseline(
        system: str,
        principal: Auth,
        account_id: Annotated[str | None, Query(pattern=IDENTIFIER_PATTERN)] = None,
        q: Annotated[str | None, Query(min_length=3, max_length=200)] = None,
    ) -> BaselineResponse:
        """One siloed system at a time, as an analyst would query it without FinGuard."""
        if Role.ANALYST not in principal.roles:
            raise AuthorizationError("Baseline lookups require the analyst role")
        tool = BASELINE_TOOLS.get(system)
        if tool is None:
            raise NotFoundError(f"Unknown system: {system}")
        args: dict[str, Any] = (
            {"query": q, "k": 3} if system == "policy" else {"account_id": account_id}
        )
        try:
            output, _ = runtime.registry.invoke(tool, args)
        except PydanticValidationError as exc:
            raise DecisionValidationError(
                f"Invalid lookup parameters: {exc.error_count()} error(s)"
            ) from exc
        return BaselineResponse(system=system, records=[d.content for d in output.drafts])

    @app.get("/api/scorecard")
    def scorecard(principal: Auth) -> JSONResponse:
        if not ({Role.ANALYST, Role.AUDITOR} & set(principal.roles)):
            raise AuthorizationError("Role not permitted to read the scorecard")
        path = Path(os.environ.get("FINGUARD_SCORECARD", "artifacts/scorecard.json"))
        if not path.exists():
            raise NotFoundError("No scorecard has been generated yet")
        return JSONResponse(json.loads(path.read_text(encoding="utf-8")))

    dist = Path(os.environ.get("FINGUARD_UI_DIST", "ui/dist"))
    if dist.is_dir():
        app.mount("/", StaticFiles(directory=str(dist), html=True), name="ui")

    return app
