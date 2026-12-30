import pytest

from labellens.eval.bootstrap import bootstrap_ci


def test_identical_values_have_no_spread():
    assert bootstrap_ci([1.0, 1.0, 1.0]) == (1.0, 1.0)


def test_interval_surrounds_the_mean():
    values = [1.0, 0.0, 1.0, 1.0, 0.0, 1.0]
    low, high = bootstrap_ci(values)
    assert 0.0 <= low < sum(values) / len(values) < high <= 1.0


def test_same_seed_gives_same_interval():
    values = [1.0, 0.0, 0.5, 1.0]
    assert bootstrap_ci(values, seed=7) == bootstrap_ci(values, seed=7)


def test_empty_list_is_an_error():
    with pytest.raises(ValueError):
        bootstrap_ci([])
