from unittest.mock import Mock

import pytest
from redis.exceptions import ConnectionError

from reliability import ProviderGate, SearchCache, SearchUnavailable


@pytest.mark.parametrize(("operation", "ttl"), [
    ("flights", 300), ("hotels", 900), ("places", 3600), ("geocode", 86400),
])
def test_cache_keys_and_expiration(operation, ttl):
    cache = SearchCache()
    cache.client = Mock()
    cache.client.get.side_effect = [None, b'{"ok":true}']
    load = Mock(return_value={"ok": True})
    assert cache.fetch(operation, {"a": 1, "b": 2}, load, dict) == {"ok": True}
    assert cache.fetch(operation, {"b": 2, "a": 1}, load, dict) == {"ok": True}
    load.assert_called_once()
    first, second = cache.client.get.call_args_list
    assert first == second
    assert cache.client.set.call_args.args[0] == first.args[0]
    assert cache.client.set.call_args.kwargs == {"ex": ttl}


def test_cache_outage_falls_back_and_failed_load_is_not_cached():
    cache = SearchCache()
    cache.client = Mock()
    cache.client.get.side_effect = ConnectionError()
    cache.client.set.side_effect = ConnectionError()
    assert cache.fetch("flights", {}, lambda: [], list) == []
    cache.client.set.reset_mock()
    with pytest.raises(SearchUnavailable):
        cache.fetch("flights", {}, Mock(side_effect=SearchUnavailable()), list)
    cache.client.set.assert_not_called()


def test_gate_limits_concurrency_and_admits_one_recovery_probe():
    clock = Mock(return_value=0)
    gate = ProviderGate(2, threshold=2, cooldown=30, clock=clock)
    with gate.enter(), gate.enter():
        with pytest.raises(SearchUnavailable, match="busy"), gate.enter():
            pytest.fail("exceeded the concurrency limit")
    for _ in range(2):
        with pytest.raises(TimeoutError), gate.enter():
            raise TimeoutError()
    with pytest.raises(SearchUnavailable), gate.enter():
        pytest.fail("circuit opened")
    clock.return_value = 30
    with gate.enter():
        with pytest.raises(SearchUnavailable), gate.enter():
            pytest.fail("second recovery probe admitted")
    with gate.enter(), gate.enter():
        pass
