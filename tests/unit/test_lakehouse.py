from finguard.synthetic import lakehouse


def test_given_written_dataset_when_read_back_then_transactions_round_trip_exactly(
    dataset, dataset_root
):
    # Act
    loaded = lakehouse.read_table(dataset_root, "transactions")

    # Assert
    assert loaded == dataset.transactions


def test_given_written_dataset_when_listed_then_ground_truth_lives_outside_runtime_tables(
    dataset_root,
):
    # Assert
    assert not (dataset_root / "tables" / "ground_truth").exists()
    assert (dataset_root / "eval" / "ground_truth").exists()


def test_given_manifest_when_read_then_dataset_is_declared_synthetic(dataset_root):
    # Act
    manifest = lakehouse.read_manifest(dataset_root)

    # Assert
    assert manifest["synthetic"] is True


def test_given_ground_truth_when_read_then_matches_generated_labels(dataset, dataset_root):
    # Act
    labels = lakehouse.read_ground_truth(dataset_root)

    # Assert
    assert labels == dataset.ground_truth


def test_given_written_delta_tables_when_inspected_then_each_has_a_transaction_log(dataset_root):
    # Assert
    assert (dataset_root / "tables" / "transactions" / "_delta_log").is_dir()
