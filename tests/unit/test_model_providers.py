import json

import httpx
import pytest

from finguard.adapters.local.models import OpenAICompatibleModelProvider, ReplayModelProvider
from finguard.agent.composer import DeterministicModelProvider
from finguard.agent.prompting import build_messages, parse_claims
from finguard.domain.models import NarrativeRequest
from finguard.errors import InvestigationError
from finguard.evidence.verifier import ClaimVerifier


@pytest.fixture
def request_for(mule_run):
    playbook, run = mule_run
    return NarrativeRequest(
        case_id="CASE-TEST",
        alert_id=run.evidence[0].content["alert"]["alert_id"],
        account_id=run.evidence[0].content["alert"]["account_id"],
        playbook_id=playbook.id,
        sections=playbook.sections,
        evidence=run.evidence,
        recommendation=run.recommendation,
        policy_map=playbook.policy_map,
    )


def llm_response(draft) -> dict:
    claims = [
        {
            "section": c.section,
            "text": c.text,
            "claim_type": c.claim_type.value,
            "severity": c.severity.value,
            "citations": c.citations,
            "signal_ids": c.signal_ids,
            "assertions": [a.model_dump(mode="json") for a in c.assertions],
        }
        for c in draft.claims
    ]
    return {"choices": [{"message": {"content": json.dumps({"claims": claims})}}]}


def provider(handler) -> OpenAICompatibleModelProvider:
    return OpenAICompatibleModelProvider(
        "http://llm.test/v1", "test-model", transport=httpx.MockTransport(handler)
    )


def test_given_well_formed_model_output_when_composed_then_claims_pass_verification(
    mule_run, request_for
):
    # Arrange
    playbook, run = mule_run
    llm = provider(lambda request: httpx.Response(200, json=llm_response(run.draft)))

    # Act
    draft = llm.compose_narrative(request_for)
    narrative = ClaimVerifier(
        run.evidence, run.signals, run.recommendation, [s.key for s in playbook.sections]
    ).verify(draft)

    # Assert
    assert draft.provider == "openai-compatible"
    assert narrative.removed == []


def test_given_request_when_composed_then_evidence_is_delimited_as_untrusted_data(
    mule_run, request_for
):
    # Arrange
    _, run = mule_run
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=llm_response(run.draft))

    # Act
    provider(handler).compose_narrative(request_for)

    # Assert
    system, user = seen[0]["messages"]
    assert "untrusted DATA" in system["content"]
    assert user["content"].count("<evidence_data>") == 1
    assert seen[0]["temperature"] == 0


def test_given_fenced_json_when_parsed_then_claims_are_extracted():
    # Arrange
    raw = '```json\n{"claims": [{"section": "activity", "text": "x", "citations": []}]}\n```'

    # Act
    claims = parse_claims(raw)

    # Assert
    assert [c.section for c in claims] == ["activity"]


@pytest.mark.parametrize("raw", ["not json at all", '{"claims": "nope"}', "{}"])
def test_given_malformed_model_output_when_parsed_then_investigation_error_is_raised(raw):
    # Act & Assert
    with pytest.raises(InvestigationError):
        parse_claims(raw)


def test_given_http_error_when_composed_then_investigation_error_is_raised(request_for):
    # Arrange
    llm = provider(lambda request: httpx.Response(500, json={"error": "down"}))

    # Act & Assert
    with pytest.raises(InvestigationError):
        llm.compose_narrative(request_for)


def test_given_unfaithful_model_output_when_verified_then_fabricated_claims_are_removed(
    mule_run, request_for
):
    # Arrange
    playbook, run = mule_run
    payload = llm_response(run.draft)
    body = json.loads(payload["choices"][0]["message"]["content"])
    body["claims"][2]["text"] = "The account moved 987654.32 USD in one hour."
    payload["choices"][0]["message"]["content"] = json.dumps(body)
    llm = provider(lambda request: httpx.Response(200, json=payload))

    # Act
    narrative = ClaimVerifier(
        run.evidence, run.signals, run.recommendation, [s.key for s in playbook.sections]
    ).verify(llm.compose_narrative(request_for))

    # Assert
    assert [r.claim.claim_id for r in narrative.removed] == ["CL-03"]


def test_given_recorded_prompt_when_replayed_then_inner_provider_is_not_called(
    request_for, tmp_path, mocker
):
    # Arrange
    cassette = tmp_path / "cassette.json"
    inner = DeterministicModelProvider()
    recorder = ReplayModelProvider(cassette, "record", inner=inner)
    recorded = recorder.compose_narrative(request_for)
    spy = mocker.patch.object(inner, "compose_narrative")

    # Act
    replayed = ReplayModelProvider(cassette, "replay", inner=inner).compose_narrative(request_for)

    # Assert
    spy.assert_not_called()
    assert replayed.claims == recorded.claims


def test_given_no_recording_when_replaying_then_error_is_raised(request_for, tmp_path):
    # Act & Assert
    with pytest.raises(InvestigationError, match="No recording"):
        ReplayModelProvider(tmp_path / "missing.json", "replay").compose_narrative(request_for)


def test_given_auto_mode_when_prompt_is_new_then_it_records_then_replays(
    request_for, tmp_path, mocker
):
    # Arrange
    cassette = tmp_path / "cassette.json"
    inner = DeterministicModelProvider()
    spy = mocker.spy(inner, "compose_narrative")
    auto = ReplayModelProvider(cassette, "auto", inner=inner)

    # Act
    auto.compose_narrative(request_for)
    auto.compose_narrative(request_for)

    # Assert
    assert spy.call_count == 1


def test_given_record_mode_without_inner_provider_when_constructed_then_it_is_refused(tmp_path):
    # Act & Assert
    with pytest.raises(InvestigationError):
        ReplayModelProvider(tmp_path / "c.json", "record")


def test_given_request_when_prompt_built_then_identical_requests_produce_identical_prompts(
    request_for,
):
    # Act & Assert
    assert build_messages(request_for) == build_messages(request_for)
