import pytest

from finguard.evals import metrics


@pytest.mark.parametrize(
    ("values", "q", "expected"),
    [
        ([], 50, None),
        ([4.0], 95, 4.0),
        ([1, 2, 3, 4], 50, 2.5),
        ([1, 2, 3, 4, 5], 95, 4.8),
        ([5, 1, 3], 0, 1.0),
        ([5, 1, 3], 100, 5.0),
    ],
)
def test_given_a_sample_when_percentile_computed_then_it_interpolates_between_ranks(
    values, q, expected
):
    # Act
    result = metrics.percentile(values, q)

    # Assert
    assert result == expected


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [({1, 2}, {1, 2}, 1.0), ({1}, {2}, 0.0), (set(), set(), 1.0), ({1, 2}, {2, 3}, 1 / 3)],
)
def test_given_two_sets_when_jaccard_computed_then_it_is_intersection_over_union(
    left, right, expected
):
    # Act & Assert
    assert metrics.jaccard(left, right) == pytest.approx(expected)


def test_given_a_single_run_when_pairwise_overlap_computed_then_it_is_undefined():
    # Act & Assert
    assert metrics.mean_pairwise_jaccard([{1, 2}]) is None


def test_given_three_runs_when_one_differs_then_overlap_averages_over_every_pair():
    # Act
    result = metrics.mean_pairwise_jaccard([{1}, {1}, {2}])

    # Assert
    assert result == pytest.approx(1 / 3)


def test_given_predictions_when_confusion_computed_then_counts_each_outcome_once():
    # Act
    counts = metrics.confusion([True, True, False, False], [True, False, True, False])

    # Assert
    assert counts == {"tp": 1, "fp": 1, "fn": 1, "tn": 1}


def test_given_no_predicted_positives_when_precision_computed_then_it_is_undefined():
    # Arrange
    counts = metrics.confusion([False, False], [True, False])

    # Act
    precision, recall = metrics.precision_recall(counts)

    # Assert
    assert precision is None
    assert recall == 0.0


def test_given_zero_denominator_when_ratio_computed_then_none_is_returned():
    # Act & Assert
    assert metrics.ratio(3, 0) is None
    assert metrics.ratio(3, 4) == 0.75
