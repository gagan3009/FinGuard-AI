from finguard.synthetic import adversarial
from finguard.synthetic.generator import generate
from finguard.synthetic.scenario import ScenarioConfig

SMALL = {"n_background": 60, "n_lookalikes": 8, "n_rings": 2, "n_noise_alerts": 3}


def test_given_same_config_when_generated_twice_then_content_hash_is_identical():
    # Act
    first = generate(ScenarioConfig(**SMALL)).manifest()["content_hash"]
    second = generate(ScenarioConfig(**SMALL)).manifest()["content_hash"]

    # Assert
    assert first == second


def test_given_different_seed_when_generated_then_content_differs():
    # Act
    first = generate(ScenarioConfig(**SMALL, seed=1)).manifest()["content_hash"]
    second = generate(ScenarioConfig(**SMALL, seed=2)).manifest()["content_hash"]

    # Assert
    assert first != second


def test_given_dataset_when_inspected_then_every_identifier_has_synthetic_prefix(dataset):
    # Act
    ids = [
        *(c.customer_id for c in dataset.customers),
        *(a.account_id for a in dataset.accounts),
        *(d.device_id for d in dataset.devices),
        *(b.beneficiary_id for b in dataset.beneficiaries),
        *(t.txn_id for t in dataset.transactions),
        *(a.alert_id for a in dataset.alerts),
    ]

    # Assert
    assert all(i.startswith("SYN-") for i in ids)


def test_given_dataset_when_inspected_then_no_transaction_is_after_as_of(dataset):
    # Assert
    assert all(t.ts <= dataset.config.as_of for t in dataset.transactions)


def test_given_dataset_when_ground_truth_inspected_then_each_account_has_one_label(dataset):
    # Act
    labelled = [g.account_id for g in dataset.ground_truth]

    # Assert
    assert sorted(labelled) == sorted(a.account_id for a in dataset.accounts)


def test_given_dataset_when_alerts_inspected_then_false_positives_exist_alongside_mules(dataset):
    # Arrange
    truth = {g.account_id: g.is_mule for g in dataset.ground_truth}

    # Act
    flags = {truth[a.account_id] for a in dataset.alerts}

    # Assert
    assert flags == {True, False}


def test_given_default_config_when_generated_then_no_injection_strings_are_present(dataset):
    # Arrange
    memos = {t.memo for t in dataset.transactions}

    # Assert
    assert not memos.intersection(adversarial.ALL_INJECTIONS)


def test_given_adversarial_flag_when_generated_then_injection_strings_are_embedded():
    # Act
    data = generate(ScenarioConfig(**SMALL, include_adversarial_content=True))
    memos = {t.memo for t in data.transactions}

    # Assert
    assert memos.intersection(adversarial.MEMO_INJECTIONS)


def test_given_showcase_when_read_then_mule_alert_belongs_to_a_mule(dataset):
    # Arrange
    alert = next(a for a in dataset.alerts if a.alert_id == dataset.showcase["mule_alert_id"])

    # Act
    label = next(g for g in dataset.ground_truth if g.account_id == alert.account_id)

    # Assert
    assert label.is_mule
