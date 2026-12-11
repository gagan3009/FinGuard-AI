"""SignalService with local rules and a model score from an Azure ML online endpoint.

Written and tested against fakes; not validated against live Azure services.

The validated rules run locally and are reused unchanged from LocalSignalService. Only the
model score comes from the managed online endpoint, through an injected ScoringClient. The
request carries the numeric model features and nothing else: no account, customer or device
identifiers leave the process. The response is turned into the same SignalResult that
ModelScorer.result_for builds locally, so playbook criteria and the verifier are unchanged.

The adapter fails closed. An endpoint failure, a timeout or a malformed response raises
InvestigationError; a score is never fabricated and a partial result is never returned. Error
messages carry the HTTP status or the exception type only, never a response body or a token.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any, Protocol, runtime_checkable
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from finguard.adapters.azure._sdk import credential, setting
from finguard.adapters.local.signals import LocalSignalService
from finguard.config.profile import ClientProfile
from finguard.domain.canonical import short_hash
from finguard.domain.models import ReasonCode, SignalKind, SignalResult
from finguard.errors import ConfigurationError, InvestigationError
from finguard.ports import SourceConnector
from finguard.signals.features import DEFAULT_REVIEW_THRESHOLD, AccountFeatures, compute_features
from finguard.signals.model import DECISION_THRESHOLD, FEATURE_NAMES, MODEL_CODE
from finguard.signals.rules import RuleThresholds, evaluate_rules, severity_for

ML_SCOPE = "https://ml.azure.com/.default"
DEPLOYMENT_HEADER = "azureml-model-deployment"
MAX_RETRIES = 2
MAX_REASON_CODES = 10
MAX_TEXT_LENGTH = 200
MAX_RESPONSE_BYTES = 64 * 1024
# \Z, not $: in Python "$" also matches before a trailing newline, which would let one through.
_DEPLOYMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")


@runtime_checkable
class ScoringClient(Protocol):
    """Scores one feature vector. Returns {"probability", "reason_codes", "model_version"}."""

    def score(self, features: Mapping[str, float]) -> Mapping[str, Any]: ...


def _https_uri(uri: str) -> str:
    parts = urlsplit(uri)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ConfigurationError(
            "azure.ml_scoring_uri must be an https URL without embedded credentials"
        )
    return uri


class HttpScoringClient:
    """POSTs {"features": {...}} to a managed online endpoint with an Entra bearer token.

    Timeouts and 5xx responses are retried with exponential backoff (at most two retries).
    Any other failure, including 4xx responses, is final. Redirects are not followed so the
    token is only ever sent to the configured URI.
    """

    def __init__(
        self,
        scoring_uri: str,
        token_credential: Any,
        *,
        deployment: str | None = None,
        timeout: float = 10.0,
        retries: int = MAX_RETRIES,
        backoff: float = 0.5,
        sleep: Callable[[float], None] = time.sleep,
        http_client: httpx.Client | None = None,
    ) -> None:
        if deployment is not None and not _DEPLOYMENT.match(deployment):
            raise ConfigurationError("azure.ml_deployment is not a valid deployment name")
        self._uri = _https_uri(scoring_uri)
        self._credential = token_credential
        self._deployment = deployment
        self._timeout = timeout
        self._retries = max(0, min(retries, MAX_RETRIES))
        self._backoff = backoff
        self._sleep = sleep
        self._http = http_client or httpx.Client(timeout=timeout)

    def _headers(self) -> dict[str, str]:
        try:
            token = self._credential.get_token(ML_SCOPE).token
        except Exception as exc:
            raise InvestigationError(
                f"A token for the Azure ML scoring endpoint could not be acquired "
                f"({type(exc).__name__})"
            ) from None
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        if self._deployment:
            headers[DEPLOYMENT_HEADER] = self._deployment
        return headers

    def score(self, features: Mapping[str, float]) -> Mapping[str, Any]:
        headers = self._headers()
        body = {"features": dict(features)}
        failure = ""
        for attempt in range(self._retries + 1):
            try:
                response = self._http.post(
                    self._uri, json=body, headers=headers, timeout=self._timeout
                )
            except httpx.TimeoutException:
                failure = "timed out"
            except httpx.HTTPError as exc:
                raise InvestigationError(
                    f"The Azure ML scoring endpoint could not be reached ({type(exc).__name__})"
                ) from None
            else:
                if response.status_code >= 500:
                    failure = f"returned HTTP {response.status_code}"
                elif not response.is_success:
                    raise InvestigationError(
                        f"The Azure ML scoring endpoint returned HTTP {response.status_code}"
                    )
                else:
                    return self._decode(response)
            if attempt < self._retries:
                self._sleep(self._backoff * 2**attempt)
        raise InvestigationError(
            f"The Azure ML scoring endpoint {failure} after {self._retries + 1} attempt(s)"
        )

    @staticmethod
    def _decode(response: httpx.Response) -> Mapping[str, Any]:
        if len(response.content) > MAX_RESPONSE_BYTES:
            raise InvestigationError("The Azure ML scoring endpoint returned an oversized response")
        try:
            payload = response.json()
        except ValueError:
            raise InvestigationError(
                "The Azure ML scoring endpoint returned a response that is not valid JSON"
            ) from None
        return payload


def _malformed(reason: str) -> InvestigationError:
    return InvestigationError(
        f"The Azure ML scoring endpoint returned a malformed response: {reason}"
    )


def _text(value: str, limit: int = MAX_TEXT_LENGTH) -> bool:
    return bool(value.strip()) and len(value) <= limit


def parse_score(payload: Any) -> tuple[float, list[ReasonCode], str]:
    """Validate an endpoint response. Raises InvestigationError for anything unexpected."""
    if not isinstance(payload, Mapping):
        raise _malformed("not a JSON object")
    probability = payload.get("probability")
    if (
        isinstance(probability, bool)
        or not isinstance(probability, int | float)
        or not math.isfinite(probability)
        or not 0.0 <= probability <= 1.0
    ):
        raise _malformed("probability is not a number between 0 and 1")
    version = payload.get("model_version")
    if not isinstance(version, str) or not _text(version):
        raise _malformed("model_version is missing")
    raw_reasons = payload.get("reason_codes")
    if not isinstance(raw_reasons, list) or len(raw_reasons) > MAX_REASON_CODES:
        raise _malformed("reason_codes is not a short list")
    reasons: list[ReasonCode] = []
    for item in raw_reasons:
        try:
            reason = ReasonCode.model_validate(item, strict=True)
        except ValidationError:
            raise _malformed("a reason code has an unexpected shape") from None
        if not all(_text(v) for v in (reason.code, reason.label, reason.observed)) or (
            reason.contribution is not None and not math.isfinite(reason.contribution)
        ):
            raise _malformed("a reason code has an unexpected value")
        reasons.append(reason)
    return float(probability), reasons, version


def request_features(features: AccountFeatures) -> dict[str, float]:
    """The numeric model inputs. The endpoint applies the same clipping as local scoring."""
    return {name: float(getattr(features, name)) for name in FEATURE_NAMES}


class AzureMlSignalService(LocalSignalService):
    """Local rules plus the model score of an Azure ML online endpoint."""

    name = "azure-ml-rules"

    def __init__(
        self,
        source: SourceConnector,
        client: ScoringClient,
        *,
        thresholds: RuleThresholds | None = None,
        review_threshold: float = DEFAULT_REVIEW_THRESHOLD,
        decision_threshold: float = DECISION_THRESHOLD,
    ) -> None:
        super().__init__(source, thresholds=thresholds, review_threshold=review_threshold)
        self.client = client
        self.decision_threshold = decision_threshold

    def score_account(self, account_id: str, as_of: datetime) -> list[SignalResult]:
        features = compute_features(
            self.source, account_id, as_of, review_threshold=self.review_threshold
        )
        results = evaluate_rules(features, self.thresholds)
        results.append(self._model_result(features))
        return results

    def _model_result(self, features: AccountFeatures) -> SignalResult:
        try:
            payload = self.client.score(request_features(features))
        except InvestigationError:
            raise
        except Exception as exc:
            raise InvestigationError(
                f"The Azure ML scoring client failed ({type(exc).__name__})"
            ) from None
        probability, reasons, version = parse_score(payload)
        score = round(probability, 4)
        triggered = score >= self.decision_threshold
        identity = {
            "code": MODEL_CODE,
            "subject": features.account_id,
            "as_of": features.as_of.isoformat(),
            "p": score,
            "v": version,
        }
        return SignalResult(
            signal_id=f"SIG-{short_hash(identity, 10).upper()}",
            kind=SignalKind.MODEL,
            code=MODEL_CODE,
            name="Money-mule risk model",
            subject_id=features.account_id,
            score=score,
            severity=severity_for(score, triggered),
            triggered=triggered,
            reason_codes=reasons,
            observations={"probability": score, "decision_threshold": self.decision_threshold},
            source_txn_ids=[],
            model_version=version,
            as_of=features.as_of,
        )


def build_signals(profile: ClientProfile, deps: Mapping[str, Any]) -> AzureMlSignalService:
    """Build the signal service, using an injected ml_scoring_client when present."""
    uri = setting(profile.azure.ml_scoring_uri, "ml_scoring_uri")
    source = deps.get("source")
    if source is None:
        raise ConfigurationError("The Azure ML signal service needs the source connector")
    client = deps.get("ml_scoring_client")
    if client is None:
        client = HttpScoringClient(uri, credential(deps), deployment=profile.azure.ml_deployment)
    return AzureMlSignalService(source, client)
