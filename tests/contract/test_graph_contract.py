import pytest

from finguard.domain.models import GraphFindingKind
from finguard.errors import NotFoundError


@pytest.mark.contract
class TestGraphContract:
    @pytest.fixture
    def mule_account(self, source, showcase):
        return source.get_alert(showcase["mule_alert_id"]).account_id

    @pytest.fixture
    def benign_account(self, source, showcase):
        return source.get_alert(showcase["benign_property_sale_alert_id"]).account_id

    def test_given_account_when_neighborhood_then_center_is_included(
        self, graph_adapter, mule_account
    ):
        # Act
        view = graph_adapter.neighborhood(mule_account)

        # Assert
        assert mule_account in {n.node_id for n in view.nodes}

    def test_given_view_when_edges_inspected_then_endpoints_are_in_view(
        self, graph_adapter, mule_account
    ):
        # Act
        view = graph_adapter.neighborhood(mule_account)
        nodes = {n.node_id for n in view.nodes}

        # Assert
        assert all(e.source in nodes and e.target in nodes for e in view.edges)

    def test_given_small_limit_when_neighborhood_then_view_is_truncated_and_bounded(
        self, graph_adapter, mule_account
    ):
        # Act
        view = graph_adapter.neighborhood(mule_account, hops=2, max_nodes=5)

        # Assert
        assert view.truncated
        assert len(view.nodes) <= 6

    def test_given_mule_when_shared_attributes_then_device_shared_with_nearby_accounts(
        self, graph_adapter, mule_account
    ):
        # Act
        findings = graph_adapter.shared_attributes(mule_account)
        devices = [f for f in findings if f.kind == GraphFindingKind.SHARED_DEVICE]

        # Assert
        assert any(f.metrics["linked_accounts"] >= 2 for f in devices)

    def test_given_mule_when_community_then_ring_is_found_with_opening_burst(
        self, graph_adapter, mule_account
    ):
        # Act
        findings = {f.kind: f for f in graph_adapter.community(mule_account)}

        # Assert
        assert findings[GraphFindingKind.COMMUNITY].metrics["size"] >= 4
        assert GraphFindingKind.OPENING_BURST in findings

    def test_given_benign_account_when_community_then_no_linked_accounts(
        self, graph_adapter, benign_account
    ):
        # Act
        community = graph_adapter.community(benign_account)[0]

        # Assert
        assert community.metrics["size"] == 1

    def test_given_mule_when_fund_flows_then_finding_has_onward_paths(
        self, graph_adapter, mule_account
    ):
        # Act
        finding = graph_adapter.fund_flows(mule_account)

        # Assert
        assert finding.kind == GraphFindingKind.FUND_FLOW
        assert finding.metrics["downstream_paths"] >= 1

    def test_given_unknown_account_when_queried_then_raises_not_found(self, graph_adapter):
        # Act & Assert
        with pytest.raises(NotFoundError):
            graph_adapter.neighborhood("SYN-ACC-99999")
