import pytest

from parity.dev_keys import development_key


@pytest.mark.parametrize("server,web,inherited,allowed", [
    ("sk_test_same", "sk_test_same", None, True),
    ("sk_live_server", "sk_test_same", None, False),
    ("sk_test_same", "sk_live_web", None, False),
    ("sk_test_same", "sk_test_other", None, False),
    ("sk_test_same", "sk_test_same", "sk_live_inherited", False),
    ("sk_live_server", "sk_live_web", "sk_test_override", True),
])
def test_live_harness_checks_effective_keys_before_writes(tmp_path, monkeypatch, server, web, inherited, allowed):
    for file, key in (("server/.env", server), ("web/.env.local", web)):
        target = tmp_path / file
        target.parent.mkdir(exist_ok=True)
        target.write_text(f'CLERK_SECRET_KEY="{key}"\n')
    monkeypatch.delenv("CLERK_SECRET_KEY", raising=False)
    if inherited:
        monkeypatch.setenv("CLERK_SECRET_KEY", inherited)
    if allowed:
        assert development_key(tmp_path) == (inherited or server)
    else:
        with pytest.raises(ValueError):
            development_key(tmp_path)
