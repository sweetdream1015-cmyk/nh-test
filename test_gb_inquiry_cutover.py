"""Dec 20 2026 overseas inquiry cutover. No live calls and no secrets."""

import io
import json
import os
import sys
from datetime import datetime, timezone

import gb_readonly_check as gb
import ladder_bot as bot
import ladder_dryrun as ladders
import tqqq_bot as tqqq

_KST = gb._KST
_UTC = timezone.utc
_BEFORE = datetime(2026, 12, 20, 10, 59, tzinfo=_KST)
_AT = datetime(2026, 12, 20, 11, 0, tzinfo=_KST)
_FRIDAY = datetime(2026, 12, 18, 19, 0, tzinfo=_KST)
_SATURDAY = datetime(2026, 12, 19, 23, 0, tzinfo=_KST)
_MAINTENANCE = datetime(2026, 12, 20, 3, 0, tzinfo=_KST)
_MONDAY = datetime(2026, 12, 21, 10, 6, tzinfo=_KST)


def _capture(fn):
    buf = io.StringIO()
    old = sys.stdout
    sys.stdout = buf
    try:
        result = fn()
    finally:
        sys.stdout = old
    return result, buf.getvalue()


def _reset():
    gb._clear_learned_inquiry_spec()
    gb._inquiry_clock = None
    os.environ.pop(gb._SPEC_ENV, None)


def _side_names(body):
    return [name for name in ("oss_sby_dit_cd", "sby_dit_cd") if name in body]


def _row(**extra):
    row = {
        "iem_cd": "NAIL",
        "fc_sec_trd_nat_cd": "200",
        "fc_orr_uit_pr": "28.000000",
        "orr_qty": "20.000000",
        "ny_cns_orr_qty": "20.000000",
        "cns_qty": "0.000000",
        "can_qty": "0.000000",
        "orr_no": 55,
        "orr_dt": "20261218",
    }
    row.update(extra)
    return row


def _legacy_row(**extra):
    row = _row(oss_sby_dit_cd="2", oss_ato_orr_sts_cd="3")
    row.update(extra)
    return row


def _new_row(**extra):
    row = _row(sby_dit_cd="2", ato_orr_sts_cd="3")
    row.update(extra)
    return row


def test_clock_and_env_choose_one_side_field():
    _reset()
    assert gb.inquiry_spec(_BEFORE) == "legacy"
    assert gb.inquiry_spec(_AT) == "new"
    assert gb.inquiry_spec(_FRIDAY) == "legacy"
    assert gb.inquiry_spec(_SATURDAY) == "legacy"
    assert gb.inquiry_spec(_MAINTENANCE) == "legacy"
    assert gb.inquiry_spec(_MONDAY) == "new"
    assert gb.inquiry_spec(datetime(2026, 12, 20, 1, 59, tzinfo=_UTC)) == "legacy"
    assert gb.inquiry_spec(datetime(2026, 12, 20, 2, 0, tzinfo=_UTC)) == "new"
    assert gb.inquiry_spec(datetime(2026, 12, 20, 10, 59)) == "legacy"
    assert gb.inquiry_spec(datetime(2026, 12, 20, 11, 0)) == "new"

    before = gb.unexecuted_input("ACCT", "20261218", "2", now=_FRIDAY)
    after = gb.unexecuted_input("ACCT", "20261221", "1", now=_MONDAY)
    assert _side_names(before) == ["oss_sby_dit_cd"]
    assert before["oss_sby_dit_cd"] == "0"
    assert before["ost_cns_dit"] == "2"
    assert before["sot_dit"] == "0"
    assert before["orr_dt"] == "20261218"
    assert _side_names(after) == ["sby_dit_cd"]
    assert after["sby_dit_cd"] == "0"
    assert after["ost_cns_dit"] == "1"

    try:
        os.environ[gb._SPEC_ENV] = " new "
        assert gb.inquiry_spec(_FRIDAY) == "new"
        forced = gb.unexecuted_input("ACCT", "20261218", "2", now=_FRIDAY)
        assert _side_names(forced) == ["sby_dit_cd"]
        os.environ[gb._SPEC_ENV] = "LEGACY"
        assert gb.inquiry_spec(_MONDAY) == "legacy"
        assert _side_names(gb.unexecuted_input("ACCT", "20261221", "2", now=_MONDAY)) == [
            "oss_sby_dit_cd"
        ]
        os.environ[gb._SPEC_ENV] = "auto"
        assert gb.inquiry_spec(_MONDAY) == "new"
        assert gb.inquiry_spec(_FRIDAY) == "legacy"
    finally:
        _reset()


def test_learned_spec_loses_to_env_and_beats_the_clock():
    _reset()
    try:
        gb._learn_inquiry_spec("new")
        assert gb.inquiry_spec(_FRIDAY) == "new"
        os.environ[gb._SPEC_ENV] = "legacy"
        assert gb.inquiry_spec(_MONDAY) == "legacy"
        assert _side_names(gb.unexecuted_input("ACCT", "20261221", "2")) == [
            "oss_sby_dit_cd"
        ]
    finally:
        _reset()


def test_response_names_quantities_and_fill_keys_match():
    _reset()
    legacy = _legacy_row()
    renamed = _new_row()
    both = _legacy_row(sby_dit_cd="2", ato_orr_sts_cd="3")
    blank_legacy = _new_row(oss_sby_dit_cd="  ", oss_ato_orr_sts_cd="")
    int_side = _new_row(sby_dit_cd=2, ato_orr_sts_cd=3)
    sell_old = _legacy_row(oss_sby_dit_cd="1")
    sell_new = _new_row(sby_dit_cd="1")

    legacy_parsed = bot._parse_row(legacy)
    new_parsed = bot._parse_row(renamed)
    assert legacy_parsed["side"] == "buy"
    assert new_parsed["side"] == "buy"
    assert bot._parse_row(sell_old)["side"] == "sell"
    assert bot._parse_row(sell_new)["side"] == "sell"
    assert ladders._side({"oss_sby_dit_cd": "02"}) == "buy"
    assert ladders._side({"sby_dit_cd": "02"}) == "buy"
    assert legacy_parsed["status"] == "3"
    assert new_parsed["status"] == "3"
    assert bot._parse_row(_new_row(ato_orr_sts_cd="2"))["status"] == "2"
    assert legacy_parsed["qty"] == 20
    assert new_parsed["qty"] == 20
    assert abs(legacy_parsed["price"] - 28) < 1e-9
    assert ladders._level_of("NAIL", legacy_parsed["price"]) == ladders._level_of("NAIL", 28)
    assert bot._share_count(legacy_parsed["filled_qty"]) == 0
    assert legacy_parsed["cancelled_qty"] == 0

    filled_old = _legacy_row(
        ny_cns_orr_qty="0.000000",
        cns_qty="20.000000",
        orr_qty=20.000000,
    )
    filled_new = _new_row(
        ny_cns_orr_qty=0.000000,
        cns_qty="20.000000",
        orr_qty="20.000000",
    )
    old_fill = bot._parse_row(filled_old)
    new_fill = bot._parse_row(filled_new)
    assert old_fill["qty"] == 0
    assert new_fill["qty"] == 0
    assert bot._share_count(old_fill["filled_qty"]) == 20
    assert bot._share_count(new_fill["filled_qty"]) == 20
    assert bot._share_count("20.000000") == 20
    assert bot._share_count(20.000000) == 20
    assert bot._share_count("10.5") == 0
    assert ladders._open_qty({"ny_cns_orr_qty": 10.25, "orr_qty": 10.5}) == 10
    assert bot._parse_row(_new_row(can_qty="1.000000"))["cancelled_qty"] == 1

    keys = [
        bot._fill_key("NAIL", legacy),
        bot._fill_key("NAIL", renamed),
        bot._fill_key("NAIL", both),
        bot._fill_key("NAIL", blank_legacy),
        bot._fill_key("NAIL", int_side),
        old_fill["key"],
        new_fill["key"],
        bot._parse_row(both)["key"],
    ]
    assert len(set(keys)) == 1
    assert bot._fill_key("NAIL", sell_old) == bot._fill_key("NAIL", sell_new)
    assert bot._fill_key("NAIL", sell_old) != keys[0]
    assert all(bot._fill_key_ok(key) for key in keys)

    bucket = tqqq._empty_bucket()
    tqqq._add_fill(bucket, old_fill, 40)
    tqqq._add_fill(bucket, new_fill, 40)
    assert bucket["filled_qty"] == 20
    assert list(bucket["parts"]) == [old_fill["key"]]

    shown = gb._shown_code(renamed, "oss_sby_dit_cd", "sby_dit_cd")
    status = gb._shown_code(renamed, "oss_ato_orr_sts_cd", "ato_orr_sts_cd")
    assert shown == "2"
    assert status == "3"
    assert "sby_dit_cd" in gb._ORDER_FIELDS
    assert "ato_orr_sts_cd" in gb._ORDER_FIELDS
    assert gb._order_like(renamed)
    assert gb._order_like(legacy)


def test_inquiry_bodies_and_fill_dedup_follow_the_clock():
    _reset()
    captured = []

    def pages(_url, body, _block):
        captured.append(dict(body))
        if body["ost_cns_dit"] == "1" and body["orr_dt"] == "20261221":
            return [
                _legacy_row(
                    orr_dt="20261221",
                    ny_cns_orr_qty="0.000000",
                    cns_qty="20.000000",
                ),
                _new_row(
                    orr_dt="20261221",
                    ny_cns_orr_qty="0.000000",
                    cns_qty="20.000000",
                ),
                _new_row(
                    orr_dt="20261221",
                    orr_no=56,
                    ato_orr_sts_cd="2",
                    ny_cns_orr_qty="0.000000",
                    cns_qty="20.000000",
                ),
                _new_row(orr_dt="20261221", orr_no=57, can_qty="1.000000", cns_qty="20.000000"),
            ]
        if body["ost_cns_dit"] == "2" and body["orr_dt"] == "20261218":
            return [
                _legacy_row(),
                _new_row(orr_no=55),
                _new_row(orr_no=58, ny_cns_orr_qty="20.000000"),
            ]
        return []

    old_pages = bot._pages
    bot._pages = pages
    try:
        opens = bot._inquiry("ACCT", _FRIDAY, "open")
        friday_bodies = list(captured)
        captured.clear()
        fills = bot._inquiry("ACCT", _MONDAY, "fill")
        monday_bodies = list(captured)
    finally:
        bot._pages = old_pages
        _reset()
    assert friday_bodies
    assert monday_bodies
    assert all(_side_names(body) == ["oss_sby_dit_cd"] for body in friday_bodies)
    assert all(body["ost_cns_dit"] == "2" for body in friday_bodies)
    assert all(_side_names(body) == ["sby_dit_cd"] for body in monday_bodies)
    assert all(body["ost_cns_dit"] == "1" for body in monday_bodies)
    assert len(opens) == 2
    assert {row["orr_no"] for row in opens} == {55, 58}
    assert all(row["qty"] == 20 and row["side"] == "buy" for row in opens)
    assert len(fills) == 1
    assert fills[0]["orr_no"] == 55
    assert bot._share_count(fills[0]["filled_qty"]) == 20


def _install_post(handler):
    calls = []

    def post(url, raw, extra):
        body = json.loads(raw.decode("utf-8"))["Input_0"]
        calls.append({"url": url, "body": body, "extra": dict(extra)})
        return handler(calls[-1])

    old = gb._post_bearer
    gb._post_bearer = post
    return calls, old


def _book(rows, msg="조회가 완료되었습니다.", code="00166"):
    return 200, {"cts": "", "cts_flag": "N"}, {
        "rsp_cd": code,
        "rsp_msg": msg,
        "Output_0": rows,
    }


def test_readonly_fallback_does_not_invent_an_empty_book():
    _reset()
    token = "supersecret-token-value"
    gb._secrets.append(token)
    original = gb._post_bearer
    caller = {
        "orr_dt": "20261220",
        "act_no": "ACCT",
        "sot_dit": "0",
        "ost_cns_dit": "2",
        "oss_sby_dit_cd": "0",
    }

    def run(handler, now):
        seen, previous = _install_post(handler)
        try:
            result, out = _capture(lambda: gb._post_unexecuted(caller, {}, now=now))
        finally:
            gb._post_bearer = previous
        return seen, result, out

    try:
        def generic(call):
            if _side_names(call["body"]) == ["oss_sby_dit_cd"]:
                return 400, {}, {"rsp_cd": "E400", "rsp_msg": "bad " + token}
            return _book([])

        seen, result, out = run(generic, _BEFORE)
        assert len(seen) == 2
        assert _side_names(seen[0]["body"]) == ["oss_sby_dit_cd"]
        assert _side_names(seen[1]["body"]) == ["sby_dit_cd"]
        assert result[0] == 400
        assert result[2]["rsp_cd"] == "E400"
        assert gb._learned_inquiry_spec == ""
        assert token not in out
        assert "ACCT" not in out
        assert all(call["url"] == gb.UNEXECUTED_URL for call in seen)
        assert caller["oss_sby_dit_cd"] == "0"
        assert "sby_dit_cd" not in caller

        def named_empty(call):
            if _side_names(call["body"]) == ["oss_sby_dit_cd"]:
                return 400, {}, {"rsp_cd": "E400", "rsp_msg": "매매구분코드 항목을 입력하세요."}
            return _book([])

        gb._clear_learned_inquiry_spec()
        seen, result, out = run(named_empty, _BEFORE)
        assert len(seen) == 2
        assert result[0] == 200
        assert result[2]["Output_0"] == []
        assert gb._learned_inquiry_spec == "new"
        assert token not in out
        assert "ACCT" not in out

        def rows_on_other(call):
            if _side_names(call["body"]) == ["sby_dit_cd"]:
                return 400, {}, {"rsp_cd": "E400", "rsp_msg": "unknown field"}
            return _book([_legacy_row()])

        gb._clear_learned_inquiry_spec()
        seen, result, _out = run(rows_on_other, _MONDAY)
        assert _side_names(seen[0]["body"]) == ["sby_dit_cd"]
        assert _side_names(seen[1]["body"]) == ["oss_sby_dit_cd"]
        assert result[0] == 200
        assert len(result[2]["Output_0"]) == 1
        assert gb._learned_inquiry_spec == "legacy"

        def down(_call):
            return 503, {}, {"rsp_cd": "E503", "rsp_msg": "down"}

        gb._clear_learned_inquiry_spec()
        seen, result, _out = run(down, _MONDAY)
        assert len(seen) == 1
        assert result[0] == 503
        assert gb._learned_inquiry_spec == ""

        def ok(call):
            assert _side_names(call["body"]) == ["sby_dit_cd"]
            return _book([_new_row()])

        gb._clear_learned_inquiry_spec()
        seen, result, _out = run(ok, _AT)
        assert len(seen) == 1
        assert result[0] == 200

        def rejected(call):
            assert _side_names(call["body"]) == ["oss_sby_dit_cd"]
            return 400, {}, {"rsp_cd": "IGW40043", "rsp_msg": "유효하지 않은 token 입니다."}

        gb._clear_learned_inquiry_spec()
        seen, result, _out = run(rejected, _BEFORE)
        assert len(seen) == 1
        assert result[0] == 400
        assert result[2]["rsp_cd"] == "IGW40043"

        os.environ[gb._SPEC_ENV] = "legacy"
        gb._clear_learned_inquiry_spec()
        seen, result, _out = run(named_empty, _MONDAY)
        assert len(seen) == 1
        assert _side_names(seen[0]["body"]) == ["oss_sby_dit_cd"]
        assert result[0] == 400
        assert gb._learned_inquiry_spec == ""
    finally:
        gb._post_bearer = original
        _reset()
        gb._secrets[:] = [item for item in gb._secrets if item != token]


def test_pages_keep_the_spec_that_returned_rows():
    _reset()
    calls = []

    def post(url, raw, extra):
        body = json.loads(raw.decode("utf-8"))["Input_0"]
        calls.append((dict(body), dict(extra), url))
        if len(calls) == 1:
            return 400, {}, {"rsp_cd": "E400", "rsp_msg": "해외증권매매구분코드 오류"}
        if len(calls) == 2:
            return 200, {"cts": "NEXT", "cts_flag": "Y"}, {
                "rsp_cd": "00165",
                "rsp_msg": "연속",
                "Output_0": [_new_row()],
            }
        return _book([])

    old = gb._post_bearer
    gb._post_bearer = post
    gb._inquiry_clock = _BEFORE
    try:
        rows, out = _capture(
            lambda: bot._pages(
                gb.UNEXECUTED_URL,
                gb.unexecuted_input("ACCT", "20261218", "2"),
                "Output_0",
            )
        )
    finally:
        gb._post_bearer = old
        _reset()
    assert rows is not None and len(rows) == 1
    assert len(calls) == 3
    assert _side_names(calls[0][0]) == ["oss_sby_dit_cd"]
    assert _side_names(calls[1][0]) == ["sby_dit_cd"]
    assert _side_names(calls[2][0]) == ["sby_dit_cd"]
    assert calls[2][1].get("cts") == "NEXT"
    assert all(url == gb.UNEXECUTED_URL for _body, _extra, url in calls)
    assert "ACCT" not in out
    caller = {
        "orr_dt": "20261218",
        "act_no": "ACCT",
        "sot_dit": "0",
        "ost_cns_dit": "2",
        "oss_sby_dit_cd": "0",
    }
    sent = gb._rewrite_side_field(caller, "new")
    assert caller["oss_sby_dit_cd"] == "0"
    assert "sby_dit_cd" not in caller
    assert _side_names(sent) == ["sby_dit_cd"]
    assert sent["sby_dit_cd"] == "0"


def test_other_overseas_endpoints_are_untouched():
    root = os.path.dirname(os.path.abspath(__file__))
    names = [
        name
        for name in os.listdir(root)
        if name.endswith(".py") and not name.startswith("test_")
    ]
    blob = "\n".join(
        open(os.path.join(root, name), encoding="utf-8").read() for name in names
    )
    assert "/gbstock/inquiry/v1/buyableAmount" not in blob
    assert "/gbstock/inquiry/v1/reservedInquiry" not in blob
    for name in ("gb_readonly_check.py", "ladder_dryrun.py"):
        text = open(os.path.join(root, name), encoding="utf-8").read()
        assert '"qut_iqr_dit_cd": "9"' in text
        assert '"fc_sec_trd_nat_cd": "200"' in text
        assert '"cur_cd": "USD"' in text
    kodex = open(os.path.join(root, "kodex_cc_bot.py"), encoding="utf-8").read()
    assert "/gbstock/inquiry/" not in kodex
    assert kodex.count("/krstock/inquiry/v1/balance") == 1


def test_empty_book_probe_accepts_only_rows_inside_the_window():
    """A fake empty book near the cutover is replaced only when the other spec has rows."""
    _reset()

    def run(now, responses, extra=None):
        seen = []

        def post(_url, raw, sent_extra):
            body = json.loads(raw.decode("utf-8"))["Input_0"]
            seen.append((body, dict(sent_extra)))
            return responses[len(seen) - 1]

        old = gb._post_bearer
        gb._post_bearer = post
        try:
            result = gb._post_unexecuted(
                gb.unexecuted_input("ACCT", "20261221", "2", now=now),
                {} if extra is None else extra,
                now=now,
            )
            learned = gb._learned_inquiry_spec
        finally:
            gb._post_bearer = old
            _reset()
        return seen, result, learned

    seen, result, learned = run(_MONDAY, [_book([]), _book([_legacy_row()])])
    assert len(seen) == 2
    assert _side_names(seen[0][0]) == ["sby_dit_cd"]
    assert _side_names(seen[1][0]) == ["oss_sby_dit_cd"]
    assert len(result[2]["Output_0"]) == 1
    assert learned == "legacy"

    seen, result, learned = run(_FRIDAY, [_book([])])
    assert len(seen) == 1
    assert _side_names(seen[0][0]) == ["oss_sby_dit_cd"]
    assert result[2]["Output_0"] == []
    assert learned == ""

    seen, result, learned = run(_MONDAY, [_book([]), _book([])])
    assert len(seen) == 2
    assert result[2]["Output_0"] == []
    assert learned == ""

    seen, _result, learned = run(_MONDAY, [_book([])], extra={"cts": "NEXT"})
    assert len(seen) == 1
    assert learned == ""


def test_generic_400_does_not_become_no_orders():
    """A failed inquiry must not look like an empty book. That would place duplicates."""
    _reset()
    calls = []

    def post(_url, raw, _extra):
        body = json.loads(raw.decode("utf-8"))["Input_0"]
        calls.append(body)
        if _side_names(body) == ["oss_sby_dit_cd"]:
            return 400, {}, {"rsp_cd": "E400", "rsp_msg": "rejected"}
        return _book([])

    old = gb._post_bearer
    gb._post_bearer = post
    gb._inquiry_clock = _BEFORE
    try:
        rows = bot._pages(
            gb.UNEXECUTED_URL,
            gb.unexecuted_input("ACCT", "20261218", "2"),
            "Output_0",
        )
    finally:
        gb._post_bearer = old
        _reset()
    assert rows is None
    assert len(calls) == 2
    assert gb._learned_inquiry_spec == ""
    assert "status 400" in bot._last_http
    assert "rsp_cd E400" in bot._last_http


def main():
    try:
        test_clock_and_env_choose_one_side_field()
        test_learned_spec_loses_to_env_and_beats_the_clock()
        test_response_names_quantities_and_fill_keys_match()
        test_inquiry_bodies_and_fill_dedup_follow_the_clock()
        test_readonly_fallback_does_not_invent_an_empty_book()
        test_pages_keep_the_spec_that_returned_rows()
        test_other_overseas_endpoints_are_untouched()
        test_empty_book_probe_accepts_only_rows_inside_the_window()
        test_generic_400_does_not_become_no_orders()
    finally:
        _reset()
    print("OK inquiry cutover")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        _reset()
        raise
