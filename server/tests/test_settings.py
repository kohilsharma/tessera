"""Invalid limiter configuration uses the reference's defaults instead of stopping startup."""

import pytest

from tessera.settings import Settings


@pytest.mark.parametrize("field,default", [("auth_rate_limit_window_ms", 60_000), ("auth_rate_limit_max", 30),
                                         ("generation_rate_limit_window_ms", 60_000), ("generation_rate_limit_max", 10)])
@pytest.mark.parametrize("value", ["invalid", "NaN", "Infinity", "-1"])
def test_bad_rate_limit_environment_uses_the_default(monkeypatch, field, default, value):
    monkeypatch.setenv(field.upper(), value)
    settings = Settings(database_url="postgres://x:x@localhost:1/tessera_probe", redis_url="redis://localhost:1", _env_file=None)
    assert getattr(settings, field) == default


def test_zero_and_empty_max_are_valid_but_zero_window_falls_back():
    settings = Settings(database_url="postgres://x:x@localhost:1/tessera_probe", redis_url="redis://localhost:1",
                        auth_rate_limit_max="", generation_rate_limit_max="0", auth_rate_limit_window_ms="0", _env_file=None)
    assert settings.auth_rate_limit_max == settings.generation_rate_limit_max == 0
    assert settings.auth_rate_limit_window_ms == 60_000


def test_a_finite_fractional_limit_is_not_replaced_with_the_default():
    settings = Settings(database_url="postgres://x:x@localhost:1/tessera_probe", redis_url="redis://localhost:1",
                        auth_rate_limit_max="1.5", _env_file=None)
    assert settings.auth_rate_limit_max == 1.5


def test_heartbeat_url_is_optional_and_read_from_the_environment(monkeypatch):
    monkeypatch.delenv("HEARTBEAT_URL", raising=False)
    settings = Settings(database_url="postgres://x:x@localhost:1/tessera_probe", redis_url="redis://localhost:1", _env_file=None)
    assert settings.heartbeat_url == ""

    monkeypatch.setenv("HEARTBEAT_URL", "https://health.example/ping")
    settings = Settings(database_url="postgres://x:x@localhost:1/tessera_probe", redis_url="redis://localhost:1", _env_file=None)
    assert settings.heartbeat_url == "https://health.example/ping"


def test_retention_window_defaults_to_seven_whole_days(monkeypatch):
    monkeypatch.delenv("RETENTION_WINDOW_DAYS", raising=False)
    settings = Settings(database_url="postgres://x:x@localhost:1/tessera_probe", redis_url="redis://localhost:1", _env_file=None)
    assert settings.retention_window_days == 7


@pytest.mark.parametrize("value", ["0", "366", "1.5"])
def test_retention_window_refuses_values_outside_one_to_365_whole_days(monkeypatch, value):
    monkeypatch.setenv("RETENTION_WINDOW_DAYS", value)
    with pytest.raises(ValueError, match=f'RETENTION_WINDOW_DAYS must be an integer between 1 and 365, got "{value}"'):
        Settings(database_url="postgres://x:x@localhost:1/tessera_probe", redis_url="redis://localhost:1", _env_file=None)


def probe_settings(**fields):
    return Settings(database_url="postgres://x:x@localhost:1/tessera_probe", redis_url="redis://localhost:1", _env_file=None, **fields)


def test_the_two_embedding_knobs_default_to_the_values_before_pv_23(monkeypatch):
    monkeypatch.delenv("EVIDENCE_NEAR_DUPLICATE_SIMILARITY", raising=False)
    monkeypatch.delenv("SEARCH_SEMANTIC_MAX_DISTANCE", raising=False)
    settings = probe_settings()
    assert settings.evidence_near_duplicate_similarity == 0.97
    assert settings.search_semantic_max_distance == 0.6


def test_the_two_embedding_knobs_are_read_from_the_environment(monkeypatch):
    monkeypatch.setenv("EVIDENCE_NEAR_DUPLICATE_SIMILARITY", "0.95")
    monkeypatch.setenv("SEARCH_SEMANTIC_MAX_DISTANCE", "0.4186")
    settings = probe_settings()
    assert (settings.evidence_near_duplicate_similarity, settings.search_semantic_max_distance) == (0.95, 0.4186)


@pytest.mark.parametrize("field,value", [("evidence_near_duplicate_similarity", "1.5"), ("evidence_near_duplicate_similarity", "-0.1"),
                                         ("search_semantic_max_distance", "2.5"), ("search_semantic_max_distance", "abc")])
def test_an_embedding_knob_out_of_range_stops_startup(monkeypatch, field, value):
    monkeypatch.setenv(field.upper(), value)
    with pytest.raises(ValueError, match=field.upper()):
        probe_settings()
