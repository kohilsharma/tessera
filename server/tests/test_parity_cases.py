import pytest

from parity.cases import load_all, load_file


def test_an_ignore_without_a_reason_is_refused(tmp_path):
    f = tmp_path / "x.toml"
    f.write_text('[[case]]\nid = "a"\nmethod = "GET"\npath = "/p"\n[[case.ignore]]\npath = "$.id"\nreason = " "\n')
    with pytest.raises(ValueError, match="no reason"):
        load_file(f)


def test_duplicate_case_ids_are_refused(tmp_path):
    for name in ("a.toml", "b.toml"):
        (tmp_path / name).write_text('[[case]]\nid = "same"\nmethod = "GET"\npath = "/p"\n')
    with pytest.raises(ValueError, match="duplicate case ids: same"):
        load_all(tmp_path)


def test_request_id_and_content_type_are_always_compared(tmp_path):
    f = tmp_path / "t.toml"
    f.write_text('[[case]]\nid = "a"\nmethod = "GET"\npath = "/p"\nheaders = ["X-Extra"]\n')
    [case] = load_file(f)
    assert case.compared_headers == ["content-type", "x-request-id", "x-extra"]
