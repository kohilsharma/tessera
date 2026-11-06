"""The comparator seam: what the parity harness says about two recorded responses."""

import json

from parity.cases import Case, Ignore
from parity.compare import Response, compare, format_report


def json_response(body: str, status: int = 200, **headers: str) -> Response:
    return Response(status, {"content-type": "application/json; charset=utf-8", **headers}, body.encode())


def case(**kw) -> Case:
    return Case(id="c1", method="GET", path="/api/v1/x", **kw)


def test_identical_responses_have_no_differences():
    a = json_response('{"a":1,"b":[true,null,"x"]}')
    assert compare(case(), a, json_response('{"a":1,"b":[true,null,"x"]}')) == []


def test_status_difference_is_reported():
    assert compare(case(), json_response("{}", 200), json_response("{}", 500)) == ["status: A 200 | B 500"]


def test_a_changed_value_is_reported_with_its_path():
    diffs = compare(case(), json_response('{"db":{"state":"ok"}}'), json_response('{"db":{"state":"broken"}}'))
    assert diffs == ['body $.db.state: A "ok" | B "broken"']


def test_a_value_inside_a_list_is_reported_with_its_index():
    diffs = compare(case(), json_response('{"items":[1,2]}'), json_response('{"items":[1,3]}'))
    assert diffs == ["body $.items[1]: A 2 | B 3"]


def test_key_order_counts():
    diffs = compare(case(), json_response('{"a":1,"b":2}'), json_response('{"b":2,"a":1}'))
    assert diffs == ['body $: key order differs: A ["a", "b"] | B ["b", "a"]']


def test_missing_and_extra_keys_are_reported():
    diffs = compare(case(), json_response('{"a":1,"b":2}'), json_response('{"a":1,"c":3}'))
    assert 'body $.b: only in A (2)' in diffs
    assert 'body $.c: only in B (3)' in diffs


def test_one_and_one_point_zero_are_different_numbers():
    assert compare(case(), json_response('{"n":1}'), json_response('{"n":1.0}')) == ["body $.n: A 1 | B 1.0"]


def test_a_list_length_difference_is_reported():
    diffs = compare(case(), json_response("[1,2]"), json_response("[1]"))
    assert diffs == ["body $: list length A 2 | B 1"]


def test_an_ignored_field_may_differ_when_both_sides_match_its_pattern():
    ignore = Ignore("$.timestamp", "wall clock", r"^\d{4}-\d\d-\d\dT[\d:.]+Z$")
    a = json_response('{"status":"ok","timestamp":"2026-11-05T10:00:00.123Z"}')
    b = json_response('{"status":"ok","timestamp":"2026-11-05T10:00:00.456Z"}')
    assert compare(case(ignore=[ignore]), a, b) == []


def test_database_ignores_do_not_enter_the_response_comparator():
    ignores = [Ignore("db.briefs.id", "id of newly created row"), Ignore("$.timestamp", "wall clock")]
    assert compare(case(ignore=ignores), json_response('{"timestamp":"a"}'), json_response('{"timestamp":"b"}')) == []


def test_an_ignored_field_in_the_wrong_format_is_still_a_difference():
    ignore = Ignore("$.timestamp", "wall clock", r"^\d{4}-\d\d-\d\dT[\d:.]+Z$")
    a = json_response('{"timestamp":"2026-11-05T10:00:00.123Z"}')
    b = json_response('{"timestamp":"2026-11-05T10:00:00.123456+00:00"}')
    assert compare(case(ignore=[ignore]), a, b) == [
        'body $.timestamp: ignored field must match ^\\d{4}-\\d\\d-\\d\\dT[\\d:.]+Z$ (wall clock); B "2026-11-05T10:00:00.123456+00:00" does not'
    ]


def test_an_ignored_field_that_is_missing_on_one_side_is_a_difference():
    ignore = Ignore("$.id", "new row id", None)
    assert compare(case(ignore=[ignore]), json_response('{"id":"x"}'), json_response("{}")) == [
        "body $.id: ignored field present in A, missing in B"
    ]


def test_only_the_chosen_headers_are_compared():
    a = json_response("{}", **{"x-powered-by": "Express", "x-extra": "1"})
    b = json_response("{}", **{"x-extra": "2"})
    assert compare(case(), a, b) == []
    assert compare(case(headers=["x-extra"]), a, b) == ["header x-extra: A '1' | B '2'"]


def test_a_missing_chosen_header_is_a_difference():
    a = json_response("{}", **{"x-request-id": "r1"})
    assert compare(case(headers=["x-request-id"]), a, json_response("{}")) == ["header x-request-id: A 'r1' | B (absent)"]


def test_non_json_bodies_are_compared_byte_for_byte_with_a_text_diff():
    a = Response(404, {"content-type": "text/html; charset=utf-8"}, b"<pre>Cannot GET /a</pre>\n")
    b = Response(404, {"content-type": "text/html; charset=utf-8"}, b"<pre>Not Found</pre>\n")
    diffs = compare(case(), a, b)
    assert len(diffs) == 1 and diffs[0].startswith("body (text) differs:\n")
    assert "-<pre>Cannot GET /a</pre>" in diffs[0] and "+<pre>Not Found</pre>" in diffs[0]


def test_json_content_type_against_html_is_a_difference_not_a_crash():
    a = json_response('{"error":"x"}', 404)
    b = Response(404, {"content-type": "text/html; charset=utf-8"}, b"<pre>x</pre>")
    assert any(d.startswith("header content-type") or d.startswith("body") for d in compare(case(), a, b))


def test_the_report_of_a_broken_case_is_readable():
    a = json_response('{"status":"ok","db":"ok"}')
    b = json_response('{"status":"ok","db":"broken"}')
    text = format_report(case(), compare(case(), a, b))
    assert text.splitlines()[0] == "FAIL c1 (GET /api/v1/x): 1 difference"
    assert '  body $.db: A "ok" | B "broken"' in text
    assert json.loads(a.body)["db"] == "ok"
