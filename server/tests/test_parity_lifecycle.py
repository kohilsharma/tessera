"""Lifecycle regressions use fake stacks, never the founder's databases or uploads."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from parity import conftest, stacks
from parity.cases import Case


def test_write_cases_run_before_the_session_scoped_readonly_pair():
    def item(writes):
        return SimpleNamespace(fspath="parity/test_parity.py", add_marker=Mock(),
                               callspec=SimpleNamespace(params={"case": Case("probe", "GET", "/", writes=writes)}))

    readonly, write, later_readonly = item(False), item(True), item(False)
    items = [readonly, write, later_readonly]
    conftest.pytest_collection_modifyitems(items)
    assert items == [write, readonly, later_readonly]


def test_a_fingerprint_mismatch_fails_teardown_and_the_summary(monkeypatch, tmp_path):
    pair = SimpleNamespace(a=SimpleNamespace(database="a"), b=SimpleNamespace(database="b"), start=Mock(), stop=Mock())
    dropped = Mock()
    monkeypatch.setattr(conftest, "make_pair", lambda *_: pair)
    monkeypatch.setattr(conftest, "drop_pair", dropped)
    monkeypatch.setattr(conftest, "fingerprint_matches_template", lambda *_: ["clone A differs"])
    monkeypatch.setattr(conftest, "RESULTS", [])
    monkeypatch.setattr(conftest, "RUN", {"started": "probe", "template": "template", "clones": [], "fingerprint": []})
    monkeypatch.setattr(conftest, "RUNS_DIR", tmp_path)
    monkeypatch.setattr(conftest, "_head", lambda: "test")
    monkeypatch.setenv("PARITY_FINGERPRINT", "1")
    monkeypatch.setenv("PARITY_LABEL", "probe")
    fixture = conftest.readonly_pair.__wrapped__("template")
    assert next(fixture) is pair
    with pytest.raises(AssertionError, match="clone A differs"):
        next(fixture)
    dropped.assert_called_once_with(pair)
    conftest.pytest_sessionfinish(None, 1)
    report = (tmp_path / "probe-probe.md").read_text()
    assert "0 passed, 1 failed" in report and "pytest exit status: 1" in report
    assert "clone A differs" in report


def test_a_refused_drop_preserves_the_clone_files(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(stacks, "SNAPSHOT_ROOT", tmp_path)
    pair = SimpleNamespace(a=SimpleNamespace(database="a"), b=SimpleNamespace(database="b"))
    for name in ("a", "b"):
        directory = tmp_path / "restores" / name
        directory.mkdir(parents=True)
        (directory / "meta.tsv").write_text("owned clone")
    monkeypatch.setattr(stacks, "restore_verify", Mock(side_effect=RuntimeError("drop refused")))
    stacks.drop_pair(pair)
    assert all((tmp_path / "restores" / name / "meta.tsv").exists() for name in ("a", "b"))
    assert "drop refused" in capsys.readouterr().err
