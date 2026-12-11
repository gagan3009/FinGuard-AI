import pytest

from finguard.errors import NotFoundError


@pytest.mark.contract
class TestKnowledgeContract:
    def test_given_query_when_search_then_best_passage_matches_topic(self, knowledge_adapter):
        # Act
        top = knowledge_adapter.search("rapid pass-through of funds", k=3)[0]

        # Assert
        assert top.passage_id == "TYP-MM-001#C1"

    def test_given_results_when_scored_then_descending(self, knowledge_adapter):
        # Act
        scores = [p.score for p in knowledge_adapter.search("devices shared accounts", k=5)]

        # Assert
        assert scores == sorted(scores, reverse=True)

    def test_given_doc_type_filter_when_search_then_only_that_type_returned(
        self, knowledge_adapter
    ):
        # Act
        results = knowledge_adapter.search("escalation criteria", k=8, doc_types=["policy"])

        # Assert
        assert results
        assert {p.doc_type for p in results} == {"policy"}

    def test_given_passage_id_when_get_passage_then_round_trips(self, knowledge_adapter):
        # Act
        passage = knowledge_adapter.get_passage("POL-ESC-001#D1")

        # Assert
        assert passage.passage_id == "POL-ESC-001#D1"
        assert "three" in passage.text

    def test_given_unknown_passage_when_get_passage_then_raises_not_found(self, knowledge_adapter):
        # Act & Assert
        with pytest.raises(NotFoundError):
            knowledge_adapter.get_passage("NOPE-001#X1")

    def test_given_same_query_when_searched_twice_then_identical_order(self, knowledge_adapter):
        # Act
        first = [p.passage_id for p in knowledge_adapter.search("account opening burst", k=5)]
        second = [p.passage_id for p in knowledge_adapter.search("account opening burst", k=5)]

        # Assert
        assert first == second

    def test_given_pack_when_doc_ids_listed_then_includes_escalation_policy(
        self, knowledge_adapter
    ):
        # Assert
        assert "POL-ESC-001" in knowledge_adapter.list_doc_ids()
