import pytest
from fastapi.testclient import TestClient

from finguard.api.app import create_app
from finguard.errors import AuditError, CaseStoreError, ConflictError


@pytest.fixture
def client(runtime) -> TestClient:
    return TestClient(create_app(runtime))


def headers(client: TestClient, user: str) -> dict[str, str]:
    token = client.post("/api/auth/dev-token", json={"user": user}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


RATIONALE = "Shared devices and collector payees support escalation."


def test_given_no_token_when_listing_alerts_then_401(client):
    # Act & Assert
    assert client.get("/api/alerts").status_code == 401


def test_given_unknown_principal_token_when_listing_alerts_then_401(client):
    # Act
    response = client.get("/api/alerts", headers={"Authorization": "Bearer dev:nobody"})

    # Assert
    assert response.status_code == 401


def test_given_analyst_when_creating_case_then_201_with_pending_review(client, showcase):
    # Act
    response = client.post(
        "/api/cases",
        json={"alert_id": showcase["mule_alert_id"]},
        headers=headers(client, "analyst-1"),
    )

    # Assert
    assert response.status_code == 201
    assert response.json()["status"] == "pending_review"
    assert response.json()["recommendation"]["action"] == "escalate"


def test_given_malformed_alert_id_when_creating_case_then_422(client):
    # Act
    response = client.post(
        "/api/cases", json={"alert_id": "x; drop"}, headers=headers(client, "analyst-1")
    )

    # Assert
    assert response.status_code == 422


@pytest.mark.parametrize("user", ["auditor-1", "agent-1"])
def test_given_non_analyst_when_deciding_then_403_and_case_stays_pending(client, showcase, user):
    # Arrange
    analyst = headers(client, "analyst-1")
    case = client.post(
        "/api/cases", json={"alert_id": showcase["mule_alert_id"]}, headers=analyst
    ).json()

    # Act
    response = client.post(
        f"/api/cases/{case['case_id']}/decision",
        json={"action": "escalate", "rationale": RATIONALE},
        headers=headers(client, user),
    )

    # Assert
    assert response.status_code == 403
    assert (
        client.get(f"/api/cases/{case['case_id']}", headers=analyst).json()["status"]
        == "pending_review"
    )


def test_given_analyst_when_deciding_twice_then_second_is_409(client, showcase):
    # Arrange
    analyst = headers(client, "analyst-1")
    case = client.post(
        "/api/cases", json={"alert_id": showcase["mule_alert_id"]}, headers=analyst
    ).json()
    url = f"/api/cases/{case['case_id']}/decision"

    # Act
    first = client.post(url, json={"action": "escalate", "rationale": RATIONALE}, headers=analyst)
    second = client.post(url, json={"action": "close", "rationale": RATIONALE}, headers=analyst)

    # Assert
    assert (first.status_code, second.status_code) == (200, 409)


def test_given_short_rationale_when_deciding_then_422(client, showcase):
    # Arrange
    analyst = headers(client, "analyst-1")
    case = client.post(
        "/api/cases", json={"alert_id": showcase["mule_alert_id"]}, headers=analyst
    ).json()

    # Act
    response = client.post(
        f"/api/cases/{case['case_id']}/decision",
        json={"action": "close", "rationale": "no"},
        headers=analyst,
    )

    # Assert
    assert response.status_code == 422


def test_given_unknown_case_when_fetched_then_404(client):
    # Act & Assert
    assert (
        client.get("/api/cases/CASE-NOPE", headers=headers(client, "analyst-1")).status_code == 404
    )


def test_given_decided_case_when_audit_verified_then_chain_is_valid(client, showcase):
    # Arrange
    analyst = headers(client, "analyst-1")
    case = client.post(
        "/api/cases", json={"alert_id": showcase["mule_alert_id"]}, headers=analyst
    ).json()
    client.post(
        f"/api/cases/{case['case_id']}/decision",
        json={"action": "escalate", "rationale": RATIONALE},
        headers=analyst,
    )

    # Act
    result = client.get("/api/audit/verify", headers=headers(client, "auditor-1")).json()

    # Assert
    assert result["valid"] is True
    assert result["events_checked"] == 4


@pytest.mark.parametrize(
    ("fmt", "content_type"),
    [("md", "text/markdown"), ("html", "text/html"), ("json", "application/json")],
)
def test_given_case_when_report_exported_then_format_is_honoured(
    client, showcase, fmt, content_type
):
    # Arrange
    analyst = headers(client, "analyst-1")
    case = client.post(
        "/api/cases", json={"alert_id": showcase["mule_alert_id"]}, headers=analyst
    ).json()

    # Act
    response = client.get(f"/api/cases/{case['case_id']}/report?format={fmt}", headers=analyst)

    # Assert
    assert response.status_code == 200
    assert response.headers["content-type"].startswith(content_type)


def test_given_html_report_when_exported_then_it_carries_a_restrictive_content_security_policy(
    client, showcase
):
    # Arrange
    analyst = headers(client, "analyst-1")
    case = client.post(
        "/api/cases", json={"alert_id": showcase["mule_alert_id"]}, headers=analyst
    ).json()

    # Act
    response = client.get(f"/api/cases/{case['case_id']}/report?format=html", headers=analyst)

    # Assert
    policy = response.headers["content-security-policy"]
    assert "default-src 'none'" in policy
    assert "script-src" not in policy


def test_given_baseline_lookup_when_account_id_is_hostile_then_422(client):
    # Act
    response = client.get(
        "/api/baseline/kyc", params={"account_id": "x; drop"}, headers=headers(client, "analyst-1")
    )

    # Assert
    assert response.status_code == 422


def test_given_baseline_lookup_when_called_then_only_raw_records_are_returned(
    client, showcase, source
):
    # Arrange
    account_id = source.get_alert(showcase["mule_alert_id"]).account_id

    # Act
    body = client.get(
        "/api/baseline/transactions",
        params={"account_id": account_id},
        headers=headers(client, "analyst-1"),
    ).json()

    # Assert
    assert body["system"] == "transactions"
    assert "recommendation" not in body["records"][0]


def test_given_auditor_when_using_baseline_then_403(client):
    # Act
    response = client.get(
        "/api/baseline/kyc",
        params={"account_id": "SYN-ACC-00001"},
        headers=headers(client, "auditor-1"),
    )

    # Assert
    assert response.status_code == 403


def test_given_api_response_when_inspected_then_security_headers_are_present(client):
    # Act
    response = client.get("/health")

    # Assert
    assert response.headers["x-content-type-options"] == "nosniff"


def test_given_api_endpoint_when_called_then_responses_are_not_cached(client):
    # Act
    response = client.get("/api/alerts", headers=headers(client, "analyst-1"))

    # Assert
    assert response.headers["cache-control"] == "no-store"


def test_given_health_endpoint_when_called_then_it_reports_synthetic_data_and_valid_audit(client):
    # Act
    body = client.get("/health").json()

    # Assert
    assert body["synthetic"] is True
    assert body["audit_valid"] is True


@pytest.fixture
def deployed_client(runtime) -> TestClient:
    runtime.profile = runtime.profile.model_copy(update={"environment": "sandbox"})
    return TestClient(create_app(runtime))


def test_given_a_deployed_environment_when_health_is_called_then_it_reveals_only_liveness(
    deployed_client, mocker, runtime
):
    # Arrange
    verify = mocker.spy(runtime.audit, "verify")

    # Act
    body = deployed_client.get("/health").json()

    # Assert
    assert body == {"status": "ok"}
    verify.assert_not_called()


def test_given_a_deployed_environment_when_status_is_called_then_a_reader_gets_the_details(
    deployed_client, runtime
):
    # Arrange
    token = runtime.identity.token_for("auditor-1")

    # Act
    response = deployed_client.get("/api/status", headers={"Authorization": f"Bearer {token}"})

    # Assert
    assert response.status_code == 200
    assert response.json()["environment"] == "sandbox"
    assert response.json()["audit_valid"] is True


def test_given_no_token_when_status_is_called_then_401(deployed_client):
    # Act & Assert
    assert deployed_client.get("/api/status").status_code == 401


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (ConflictError("changed by another writer"), 409),
        (AuditError("audit store down"), 503),
        (CaseStoreError("case store down"), 503),
    ],
)
def test_given_service_integrity_error_when_deciding_then_it_maps_to_a_status_code(
    client, runtime, mocker, showcase, error, status
):
    # Arrange
    case = client.post(
        "/api/cases",
        json={"alert_id": showcase["mule_alert_id"]},
        headers=headers(client, "analyst-1"),
    ).json()
    mocker.patch.object(runtime.service, "decide", side_effect=error)

    # Act
    response = client.post(
        f"/api/cases/{case['case_id']}/decision",
        json={"action": "escalate", "rationale": RATIONALE},
        headers=headers(client, "analyst-1"),
    )

    # Assert
    assert response.status_code == status
