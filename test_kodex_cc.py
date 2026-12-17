"""KODEX 498400 rung and fill logic. No broker calls."""

import io
import json
import os
import re
import sys
import tempfile
from datetime import datetime

import gb_readonly_check as gb
import kodex_cc_bot as kodex
import ladder_bot as bot
import restore_ladder_state as restore
import restore_kodex_cc_state as restore_kodex

_NOW = datetime(2026, 12, 4, 9, 5, tzinfo=bot.KST)
_BEFORE = datetime(2026, 12, 4, 15, 19, tzinfo=bot.KST)
_CUTOFF = datetime(2026, 12, 4, 15, 20, tzinfo=bot.KST)
_AFTER = datetime(2026, 12, 4, 15, 21, tzinfo=bot.KST)
_ORIG_NOW = bot._now_kst
_ORIG_POST = gb._post_bearer


def _capture(fn):
    buf = io.StringIO()
    old = sys.stdout
    sys.stdout = buf
    try:
        result = fn()
    finally:
        sys.stdout = old
    return result, buf.getvalue()


def _run_main(now, post, state=None):
    """Run kodex.main at `now` with a fake broker. Returns code, output, path."""
    directory = tempfile.mkdtemp()
    path = os.path.join(directory, "state.json")
    token_path = os.path.join(directory, "token.json")
    os.environ["KODEX_CC_STATE_PATH"] = path
    os.environ["NHPLUG_TOKEN_PATH"] = token_path
    os.environ["NHPLUG_ACCOUNT_SUFFIX"] = "201-12"
    os.environ["NHPLUG_APP_KEY"] = "k" * 8
    os.environ["NHPLUG_APP_SECRET"] = "s" * 8
    os.environ["KODEX_CC_LIVE"] = "on"
    os.environ.pop("KODEX_CC_START_RUNG", None)
    with open(token_path, "w", encoding="utf-8") as handle:
        json.dump({"access_token": "t" * 24, "expires_at": 9999999999}, handle)
    if state is not None:
        assert kodex.save_state(state) is True
    old = (bot._now_kst, bot._TOKEN_PATH, gb._post_bearer)
    bot._TOKEN_PATH = token_path
    bot._now_kst = lambda: now
    gb._post_bearer = post
    try:
        code, out = _capture(kodex.main)
    finally:
        bot._now_kst, bot._TOKEN_PATH, gb._post_bearer = old
    return code, out, path


def _acctinfo():
    return 200, {}, {
        "rsp_cd": "00000",
        "rsp_msg": "완료",
        "Output_0": [{"acct_type": "01", "acct_no": "201-12-681235"}],
    }


def _book(url, rows):
    payload = {"rsp_cd": "00000", "rsp_msg": "조회가 완료되었습니다."}
    if url.endswith("/balance"):
        payload["Output_0"] = {"dca": 1}
        payload["Output_1"] = [{"iem_cd": "498400", "itg_bnc_qty": 0}]
    else:
        payload["Output_0"] = rows
    return 200, {"cts_flag": "N"}, payload


def _buy(price, qty, filled, number, remain=None, code="498400", side="현금매수"):
    if remain is None:
        remain = qty - filled
    return {
        "iem_cd": code,
        "sby_dit_cd_nm": side,
        "itg_orr_no": number,
        "orr_pr": price,
        "orr_qty": qty,
        "tot_cns_qty": filled,
        "ny_cns_qty": remain,
        "can_qty": 0,
    }


def _state(rung=0, remaining=None, number="", qty=0, filled=0, day="20261204"):
    state = kodex.fresh_state()
    state["rung"] = rung
    state["remaining"] = RUNGS_QTY[rung] if remaining is None else remaining
    state["order_no"] = number
    state["order_date"] = day if number else ""
    state["order_qty"] = qty
    state["order_filled"] = filled
    return state


RUNGS_QTY = [500, 600, 700, 800, 900, 1000]


def test_rungs_and_fresh_state():
    assert kodex.RUNGS == (
        (12500, 500),
        (11300, 600),
        (10300, 700),
        (9400, 800),
        (8600, 900),
        (7900, 1000),
    )
    assert kodex.CODE == "498400"
    state = kodex.fresh_state()
    assert state["rung"] == 0
    assert state["remaining"] == 500
    assert state["order_no"] == ""
    assert state["done"] is False
    assert kodex.clean_state({"program": "other"})["rung"] == 0
    kept = kodex.clean_state(
        {
            "program": "kodex-cc",
            "rung": 2,
            "remaining": 650,
            "order_no": "0012",
            "order_date": "20261204",
            "order_qty": 700,
            "order_filled": 50,
            "seq": 3,
            "saved_at": 4,
        }
    )
    assert kept["rung"] == 2 and kept["remaining"] == 650
    assert kept["order_no"] == "12"
    assert kept["order_filled"] == 50
    broken = kodex.clean_state({"program": "kodex-cc", "rung": 9, "remaining": 1})
    assert broken["rung"] == 0 and broken["remaining"] == 500


def test_code_and_hours():
    assert kodex.is_code("498400")
    assert kodex.is_code("A498400")
    assert kodex.is_code("498400.000")
    assert kodex.is_code(498400)
    assert not kodex.is_code("005930")
    assert not kodex.is_code("TQQQ")
    assert not kodex.is_code("1498400")
    assert kodex.before_cutoff(_BEFORE)
    assert not kodex.before_cutoff(_CUTOFF)
    assert not kodex.before_cutoff(_AFTER)
    assert kodex.before_cutoff(_NOW)
    assert kodex.market_closed(datetime(2026, 12, 5, 9, 5, tzinfo=bot.KST))
    assert kodex.market_closed(datetime(2026, 12, 6, 9, 5, tzinfo=bot.KST))
    assert not kodex.market_closed(_NOW)
    assert not kodex.market_closed(datetime(2026, 12, 30, 9, 5, tzinfo=bot.KST))
    for day in kodex._HOLIDAYS:
        assert day.weekday() < 5, day
    assert datetime(2026, 12, 31).date() in kodex._HOLIDAYS
    assert datetime(2027, 12, 31).date() in kodex._HOLIDAYS
    assert datetime(2026, 12, 25).date() in kodex._HOLIDAYS
    assert datetime(2026, 5, 1).date() in kodex._HOLIDAYS
    assert datetime(2026, 6, 3).date() in kodex._HOLIDAYS
    assert datetime(2027, 1, 1).date() in kodex._HOLIDAYS
    assert datetime(2026, 12, 4).date() not in kodex._HOLIDAYS
    assert kodex.market_closed(datetime(2026, 12, 31, 10, 0, tzinfo=bot.KST))
    assert kodex.market_closed(datetime(2027, 12, 31, 10, 0, tzinfo=bot.KST))


def _at(hour, minute):
    return datetime(2026, 12, 4, hour, minute, tzinfo=bot.KST)


def test_regular_session_guard():
    """Outside 09:00-15:20 KST the bot skips and does not send an order."""
    cases = (
        (0, 5, False, "skip: before 09:00"),
        (8, 59, False, "skip: before 09:00"),
        (9, 0, True, None),
        (15, 19, True, None),
        (15, 20, False, "skip: after 15:20"),
    )
    for hour, minute, open_session, message in cases:
        moment = _at(hour, minute)
        assert kodex.before_cutoff(moment) is open_session
        assert kodex.session_skip(moment) == message
        assert not kodex.market_closed(moment)

    def boom(*_args):
        raise AssertionError("order")

    for moment in (_at(0, 5), _at(8, 59)):
        code, out = _capture(
            lambda moment=moment: kodex.run_once(
                kodex.fresh_state(), [], [], 0, moment, True, None, boom, boom
            )
        )
        assert code[0] == 0, out
        assert "skip: before 09:00" in out
        assert "ERROR" not in out
        assert "ORDER" not in out
        assert out.endswith("OK live\n")

    code, out = _capture(
        lambda: kodex.run_once(
            kodex.fresh_state(), [], [], 0, _at(0, 5), False, None, boom, boom
        )
    )
    assert code[0] == 0, out
    assert "skip: before 09:00" in out
    assert "ORDER" not in out
    assert out.endswith("OK dry\n")

    held = _state(number="77", qty=500, remaining=500)
    row = _buy(12500, 500, 500, 77, remain=0)
    advanced = kodex.plan(held, [row], [], _at(0, 5))
    assert advanced["fills"] == [(12500, 500, 0)]
    assert advanced["state"]["rung"] == 1
    assert advanced["state"]["remaining"] == 600
    assert advanced["place"] is None
    assert advanced["waiting"] is True
    code, out = _capture(
        lambda: kodex.run_once(held, [row], [], 500, _at(0, 5), True, None, boom, boom)
    )
    assert code[0] == 0, out
    assert "FILL 498400 12500 qty 500 remaining 0" in out
    assert "skip: before 09:00" in out
    assert code[1]["rung"] == 1
    assert code[1]["order_no"] == ""

    calls = []

    def place(price, qty):
        calls.append((price, qty))
        return "ok", "501"

    for moment in (_at(9, 0), _at(15, 19)):
        calls.clear()
        code, out = _capture(
            lambda moment=moment: kodex.run_once(
                kodex.fresh_state(), [], [], 0, moment, True, None, place, boom
            )
        )
        assert code[0] == 0, out
        assert calls == [(12500, 500)]
        assert "ORDER 498400 BUY 12500 qty 500 placed" in out
        assert "skip:" not in out

    code, out = _capture(
        lambda: kodex.run_once(
            kodex.fresh_state(), [], [], 0, _at(15, 20), True, None, boom, boom
        )
    )
    assert code[0] == 0, out
    assert "skip: after 15:20" in out
    assert "skip: before 09:00" not in out
    assert "ORDER" not in out

    # A cancel already in flight still goes out at the close. Before the
    # open it stays saved and the order API is not called.
    resting = _state(number="77", qty=500, remaining=500)
    resting["cancel_no"] = "77"
    open_row = _buy(12500, 500, 0, "77", remain=500)

    def cancel(number):
        calls.append(number)
        return True

    calls.clear()
    code, out = _capture(
        lambda: kodex.run_once(
            resting, [], [open_row], 0, _at(15, 20), True, None, boom, cancel
        )
    )
    assert calls == ["77"]
    assert "CANCEL 498400 no 77 placed" in out
    assert "ORDER" not in out
    assert code[0] == 0

    calls.clear()
    code, out = _capture(
        lambda: kodex.run_once(
            resting, [], [open_row], 0, _at(0, 5), True, None, boom, cancel
        )
    )
    assert calls == []
    assert "skip: before 09:00" in out
    assert "CANCEL" not in out
    assert code[0] == 0
    assert code[1]["cancel_no"] == "77"

    urls = []
    filled = _buy(12500, 500, 500, "77", remain=0)

    def post(url, body, headers):
        urls.append(url)
        if (
            url.endswith("/cashBuy")
            or url.endswith("/cancel")
            or "buyableQuantity" in url
        ):
            raise AssertionError(url)
        if url.endswith("/n2/acctinfo"):
            return _acctinfo()
        if "dailyOrderExecution" in url:
            sent = json.loads(body.decode("utf-8"))["Input_0"]
            rows = [] if sent.get("ost_cns_dit") == "2" else [filled]
            return _book(url, rows)
        if url.endswith("/balance"):
            return _book(url, [])
        raise AssertionError(url)

    saved = _state(number="77", qty=500, filled=0, remaining=500, day="20261203")
    code, out, path = _run_main(_at(0, 5), post, saved)
    assert code == 0, out
    assert "skip: before 09:00" in out
    assert "FILL 498400 12500 qty 500 remaining 0" in out
    assert "ERROR" not in out
    assert "ORDER" not in out
    assert "201-12-681235" not in out
    assert not any(
        url.endswith("/cashBuy") or url.endswith("/cancel") or "buyableQuantity" in url
        for url in urls
    )
    assert any("dailyOrderExecution" in url for url in urls)
    stored = json.load(open(path, encoding="utf-8"))
    assert stored["rung"] == 1 and stored["remaining"] == 600
    assert stored["order_no"] == ""


def test_krx_closed_code_is_a_skip():
    """rsp_cd 23962 exits 0. Any other reject is still a failure."""
    old_post = gb._post_bearer
    try:
        _krx_closed_code_is_a_skip()
    finally:
        gb._post_bearer = old_post


def _krx_closed_code_is_a_skip():
    def post(status, payload):
        def _post(url, body, headers):
            return status, {}, payload

        gb._post_bearer = _post

    post(400, {"rsp_cd": "23962", "rsp_msg": "KRX의 매매가능 시간이 아닙니다."})
    code, out = _capture(lambda: kodex._post_object("cashBuy", kodex.BUY_URL, {}))
    assert code is kodex._KRX_CLOSED
    assert out == ""
    post(200, {"rsp_cd": 23962, "rsp_msg": "closed"})
    assert kodex._post_object("cashBuy", kodex.BUY_URL, {}) is kodex._KRX_CLOSED
    post(200, {"message": {"msg_code": "23962", "usr_msg": "closed"}})
    assert kodex._post_object("buyableQuantity", kodex.BUYABLE_URL, {}) is kodex._KRX_CLOSED

    post(400, {"rsp_cd": "E100", "rsp_msg": "rejected"})
    code, out = _capture(lambda: kodex._post_object("cashBuy", kodex.BUY_URL, {}))
    assert code is None
    assert "ERROR http cashBuy" in out
    assert "rsp_cd E100" in out

    def reject(price, qty):
        return "reject", ""

    code, out = _capture(
        lambda: kodex.run_once(
            kodex.fresh_state(), [], [], 0, _NOW, True, None, reject, None
        )
    )
    assert code[0] == 1
    assert "ERROR reject" in out
    assert "OK live" not in out

    def closed(price, qty):
        return "closed", ""

    code, out = _capture(
        lambda: kodex.run_once(
            kodex.fresh_state(), [], [], 0, _NOW, True, None, closed, None
        )
    )
    assert code[0] == 0, out
    assert "skip: KRX closed" in out
    assert "ERROR" not in out
    assert code[1]["order_no"] == ""

    resting = _state(number="77", qty=500, remaining=500)
    resting["cancel_no"] = "77"
    open_row = _buy(12500, 500, 0, "77", remain=500)

    def cancel_closed(number):
        return "closed"

    code, out = _capture(
        lambda: kodex.run_once(
            resting, [], [open_row], 0, _NOW, True, None, reject, cancel_closed
        )
    )
    assert code[0] == 0, out
    assert "skip: KRX closed" in out
    assert "ERROR" not in out
    assert "ORDER" not in out
    assert code[1]["cancel_no"] == "77"

    def inquiry(url, body, headers, order):
        if url.endswith("/n2/acctinfo"):
            return _acctinfo()
        if "dailyOrderExecution" in url or url.endswith("/balance"):
            return _book(url, [])
        if "buyableQuantity" in url:
            if order.get("buyable") == "closed":
                return 200, {}, {"rsp_cd": "23962", "rsp_msg": "closed"}
            return 200, {}, {"rsp_msg": "완료", "Output_0": {"csh_orr_pbl_qty": 500}}
        if url.endswith("/cashBuy"):
            order["buys"] = order.get("buys", 0) + 1
            if order.get("buy") == "closed":
                return 400, {}, {
                    "rsp_cd": "23962",
                    "rsp_msg": "KRX의 매매가능 시간이 아닙니다.",
                }
            return 400, {}, {"rsp_cd": "E100", "rsp_msg": "rejected"}
        raise AssertionError(url)

    closed_buyable = {"buyable": "closed"}

    def post_buyable(url, body, headers):
        return inquiry(url, body, headers, closed_buyable)

    code, out, path = _run_main(_NOW, post_buyable)
    assert code == 0, out
    assert "skip: KRX closed" in out
    assert "ERROR" not in out
    assert closed_buyable.get("buys", 0) == 0
    assert json.load(open(path, encoding="utf-8"))["order_no"] == ""

    closed_order = {"buy": "closed"}

    def post_order(url, body, headers):
        return inquiry(url, body, headers, closed_order)

    code, out, path = _run_main(_NOW, post_order)
    assert code == 0, out
    assert "skip: KRX closed" in out
    assert "ERROR" not in out
    assert closed_order.get("buys") == 1
    assert json.load(open(path, encoding="utf-8"))["order_no"] == ""

    other = {}

    def post_other(url, body, headers):
        return inquiry(url, body, headers, other)

    code, out, _path = _run_main(_NOW, post_other)
    assert code == 1, out
    assert "ERROR reject" in out
    assert "ERROR http cashBuy" in out
    assert "rsp_cd E100" in out
    assert "skip: KRX closed" not in out


def test_partial_fill_reduces_remaining_and_holds_open_order():
    state = _state(number="77", qty=500, filled=0, remaining=500)
    original = json.dumps(state)
    row = _buy(12500, 500, 100, 77, remain=400)
    result = kodex.plan(state, [row, dict(row)], [row], _NOW)
    assert json.loads(original)["remaining"] == 500
    assert result["fills"] == [(12500, 100, 400)]
    assert result["state"]["remaining"] == 400
    assert result["state"]["order_filled"] == 100
    assert result["state"]["rung"] == 0
    assert result["place"] is None
    assert result["done"] is False
    again = kodex.plan(result["state"], [row], [row], _NOW)
    assert again["fills"] == []
    assert again["state"]["remaining"] == 400
    assert again["place"] is None


def test_partial_then_expired_places_the_remainder():
    state = _state(number="77", qty=500, filled=100, remaining=400)
    row = _buy(12500, 500, 100, 77, remain=0)
    result = kodex.plan(state, [row], [], _NOW)
    assert result["fills"] == []
    assert result["place"] == (12500, 400)
    later = _buy(12500, 500, 250, 77, remain=0)
    moved = kodex.plan(state, [later], [], _NOW)
    assert moved["fills"] == [(12500, 150, 250)]
    assert moved["place"] == (12500, 250)
    # Two copies of the same total are not added together.
    doubled = kodex.plan(state, [later, dict(later)], [], _NOW)
    assert doubled["state"]["remaining"] == 250


def test_full_fill_advances_and_places_the_next_rung_before_cutoff():
    state = _state(number="77", qty=500, filled=0, remaining=500)
    row = _buy(12500, 500, 500, 77, remain=0)
    early = kodex.plan(state, [row], [], _BEFORE)
    assert early["fills"] == [(12500, 500, 0)]
    assert early["state"]["rung"] == 1
    assert early["state"]["remaining"] == 600
    assert early["state"]["order_no"] == ""
    assert early["place"] == (11300, 600)
    assert early["done"] is False
    # The completed order's quantity is not applied to the new rung.
    assert early["state"]["order_filled"] == 0
    late = kodex.plan(state, [row], [], _CUTOFF)
    assert late["state"]["rung"] == 1
    assert late["state"]["remaining"] == 600
    assert late["place"] is None
    assert late["waiting"] is True
    after = kodex.plan(state, [row], [], _AFTER)
    assert after["place"] is None and after["waiting"] is True


def test_last_rung_stops():
    state = _state(rung=5, number="9", qty=1000, filled=0, remaining=1000)
    row = _buy(7900, 1000, 1000, "9", remain=0)
    result = kodex.plan(state, [row], [], _NOW)
    assert result["done"] is True
    assert result["place"] is None
    assert result["fills"] == [(7900, 1000, 0)]
    assert result["state"]["remaining"] == 0
    again = kodex.plan(result["state"], [row], [], _NOW)
    assert again["done"] is True
    assert again["fills"] == []
    assert again["place"] is None
    partial = _state(rung=5, number="9", qty=1000, filled=0, remaining=1000)
    part = _buy(7900, 1000, 100, "9", remain=900)
    held = kodex.plan(partial, [part], [part], _NOW)
    assert held["state"]["rung"] == 5
    assert held["state"]["remaining"] == 900
    assert held["place"] is None
    assert held["done"] is False


def test_other_orders_are_not_fills_and_not_cancels():
    state = _state(number="77", qty=500, filled=0, remaining=500)
    foreign = _buy(12500, 500, 500, "77", code="TQQQ")
    other = _buy(12500, 500, 500, "88", code="005930")
    sell = _buy(12500, 500, 500, "77", side="현금매도")
    result = kodex.plan(state, [foreign, other, sell], [foreign, other, sell], _NOW)
    assert result["fills"] == []
    assert result["state"]["remaining"] == 500
    assert result["cancel_no"] == ""
    assert result["place"] == (12500, 500)
    # A different 498400 buy at the same price blocks a second order.
    stranger = _buy(11300, 10, 0, "55", remain=10)
    same = _buy(12500, 10, 0, "56", remain=10)
    blocked = kodex.plan(state, [], [stranger, same], _NOW)
    assert blocked["place"] is None
    assert blocked["cancel_no"] == ""
    # A different price does not block, and is not cancelled.
    clear = kodex.plan(state, [], [stranger], _NOW)
    assert clear["place"] == (12500, 500)
    assert clear["cancel_no"] == ""


def test_number_fallback_is_one_row_only():
    state = _state(number="77", qty=500, filled=0, remaining=500)
    alt = _buy(12500, 500, 80, "999", remain=420)
    one = kodex.plan(state, [alt], [alt], _NOW)
    assert one["fills"] == [(12500, 80, 420)]
    assert one["place"] is None
    twin = _buy(12500, 500, 80, "1000", remain=420)
    two = kodex.plan(state, [alt, twin], [alt, twin], _NOW)
    assert two["fills"] == []
    assert two["place"] is None


def test_adopt_does_not_double_count():
    state = _state(remaining=500)
    row = _buy(12500, 500, 100, "77", remain=400)
    adopted = kodex.plan(state, [row], [row], _NOW)
    assert adopted["state"]["order_no"] == "77"
    assert adopted["fills"] == [(12500, 100, 400)]
    assert adopted["place"] is None
    # Already-counted shares stay put when the order number was lost.
    saved = _state(remaining=400)
    saved["order_qty"] = 0
    again = kodex.plan(saved, [row], [row], _NOW)
    assert again["state"]["order_no"] == "77"
    assert again["fills"] == []
    assert again["state"]["remaining"] == 400
    assert again["place"] is None


def test_override_cancels_only_our_domestic_order():
    state = _state(number="77", qty=500, filled=0, remaining=500)
    row = _buy(12500, 500, 0, "77", remain=500)
    other = _buy(10300, 700, 0, "88", remain=700)
    result = kodex.plan(state, [], [row, other], _NOW, override=2)
    assert result["state"]["rung"] == 2
    assert result["state"]["remaining"] == 700
    assert result["state"]["order_no"] == ""
    assert result["cancel_no"] == "77"
    # 88 is already working at the new price, so no second buy is added.
    assert result["place"] is None
    assert result["cancel_no"] != "88"
    only_ours = kodex.plan(state, [], [row], _NOW, override=2)
    assert only_ours["cancel_no"] == "77"
    assert only_ours["place"] == (10300, 700)
    gone = kodex.plan(state, [], [other], _NOW, override=2)
    assert gone["cancel_no"] == ""
    assert gone["place"] is None


def test_dry_run_places_nothing_and_live_places_once():
    state = kodex.fresh_state()
    calls = []

    def place(price, qty):
        calls.append(("place", price, qty))
        return "ok", "501"

    def cancel(number):
        calls.append(("cancel", number))
        return True

    code, out = _capture(
        lambda: kodex.run_once(state, [], [], 0, _NOW, False, None, place, cancel)
    )
    assert code[0] == 0
    assert calls == []
    assert out == (
        "OPEN balance 498400 qty 0\n"
        "OPEN 498400 none\n"
        "ORDER 498400 BUY 12500 qty 500 dry\n"
        "OK dry\n"
    )
    code, out = _capture(
        lambda: kodex.run_once(state, [], [], 0, _NOW, True, None, place, cancel)
    )
    assert code[0] == 0
    assert calls == [("place", 12500, 500)]
    assert "ORDER 498400 BUY 12500 qty 500 placed" in out
    assert "OK live" in out
    assert code[1]["order_no"] == "501"
    assert code[1]["order_qty"] == 500
    assert code[1]["order_date"] == "20261204"

    held = _state(number="77", qty=500, filled=0, remaining=500)
    row = _buy(12500, 500, 100, 77, remain=400)
    calls.clear()
    code, out = _capture(
        lambda: kodex.run_once(held, [row], [row], 100, _NOW, False, None, place, cancel)
    )
    assert calls == []
    assert "FILL 498400 12500 qty 100 remaining 400" in out
    assert "OPEN 498400 BUY 12500 qty 400 no 77" in out
    assert "ORDER" not in out
    assert out.endswith("OK dry\n")

    done = kodex.plan(
        _state(rung=5, number="9", qty=1000, remaining=1000),
        [_buy(7900, 1000, 1000, "9", remain=0)],
        [],
        _NOW,
    )["state"]
    code, out = _capture(
        lambda: kodex.run_once(done, [], [], 4500, _NOW, False, None, place, cancel)
    )
    assert "OPEN 498400 done" in out
    assert "ORDER" not in out
    assert calls == []


def test_live_cancel_then_place_and_a_failed_cancel_sends_nothing():
    state = _state(number="77", qty=500, remaining=500)
    row = _buy(12500, 500, 0, "77", remain=500)
    calls = []

    def place(price, qty):
        calls.append(("place", price, qty))
        return "ok", "900"

    def cancel(number):
        calls.append(("cancel", number))
        return True

    code, out = _capture(
        lambda: kodex.run_once(
            state, [], [row], 0, _NOW, False, 2, place, cancel
        )
    )
    assert calls == []
    assert "CANCEL 498400 no 77 dry" in out
    assert "ORDER 498400 BUY 10300 qty 700 dry" in out
    assert "OK dry" in out
    assert code[1]["cancel_no"] == "77"
    assert code[1]["rung"] == 2

    calls.clear()
    code, out = _capture(
        lambda: kodex.run_once(state, [], [row], 0, _NOW, True, 2, place, cancel)
    )
    assert calls == [("cancel", "77"), ("place", 10300, 700)]
    assert "CANCEL 498400 no 77 placed" in out
    assert "ORDER 498400 BUY 10300 qty 700 placed" in out
    assert code[1]["order_no"] == "900"
    assert code[1]["cancel_no"] == ""

    calls.clear()

    def reject(number):
        calls.append(("cancel", number))
        return False

    code, out = _capture(
        lambda: kodex.run_once(state, [], [row], 0, _NOW, True, 2, place, reject)
    )
    assert calls == [("cancel", "77")]
    assert "ERROR reject" in out
    assert "ORDER" not in out
    assert "OK live" not in out


def test_order_bodies_and_buyable_gate():
    body = kodex.buy_body("201-12-681235", 12500, 500)
    assert body == {
        "act_no": "201-12-681235",
        "iem_cd": "498400",
        "orr_qty": 500,
        "orr_pr": 12500,
        "nmn_pr_tp_cd": "01",
        "orr_cnd_dit_cd": "00",
        "ssl_nmn_pr_dit_cd": "00",
        "rmt_mkt_cd": "KRX",
        "sor_mkt_sli_yn": "N",
    }
    assert "gbstock" not in kodex.BUY_URL
    assert kodex.BUY_URL.endswith("/krstock/order/v1/cashBuy")
    assert kodex.CANCEL_URL.endswith("/krstock/order/v1/cancel")
    assert kodex.EXEC_URL.endswith("/krstock/inquiry/v1/dailyOrderExecution")
    assert kodex.BALANCE_URL.endswith("/krstock/inquiry/v1/balance")
    assert kodex.BUYABLE_URL.endswith("/krstock/inquiry/v1/buyableQuantity")
    cancel = kodex.cancel_body("201-12-681235", "77")
    assert cancel["org_mkt_orr_no"] == 77
    assert cancel["all_pat_dit_cd"] == "1"
    assert cancel["iem_cd"] == "498400"
    assert "fc_sec_trd_nat_cd" not in body
    assert "fc_sec_trd_nat_cd" not in cancel
    assert kodex.execution_body("201-12-681235", "20261204", False)["ost_cns_dit"] == "0"
    assert kodex.execution_body("201-12-681235", "20261204", True)["ost_cns_dit"] == "2"
    assert kodex.execution_body("201-12-681235", "20261204", False)["orr_mkt_cd"] == "00"
    assert kodex.balance_body("201-12-681235")["qut_dit_cd"] == "KRX"
    assert kodex.buyable_body("201-12-681235", 12500)["ost_dit_cd"] == "1"
    assert kodex.buyable_body("201-12-681235", 12500)["nmn_pr_tp_cd"] == "01"
    assert kodex._enough_cash({"csh_orr_pbl_qty": 500}, 500)
    assert not kodex._enough_cash({"csh_orr_pbl_qty": 499}, 500)
    assert not kodex._enough_cash({}, 1)
    posted = []

    def post(payload):
        posted.append(payload)
        return {"mkt_orr_no": 42}

    # The gate lives in main's place closure. Mirror it here.
    def send(qty, cash):
        if cash is None or not kodex._enough_cash({"csh_orr_pbl_qty": cash}, qty):
            return "short", ""
        block = post(kodex.buy_body("acct", 12500, qty))
        return "ok", kodex._order_block_no(block)

    assert send(500, 10) == ("short", "")
    assert posted == []
    assert send(500, 500) == ("ok", "42")
    assert posted[0]["orr_qty"] == 500
    dates = kodex.query_dates({"order_date": "20261203"}, "20261204")
    assert dates == ["20261204", "20261203"]
    assert kodex.query_dates({"order_date": "20261204"}, "20261204") == ["20261204"]


def test_balance_and_rows_ignore_other_names():
    rows = [
        {"iem_cd": "005930", "itg_bnc_qty": 99999},
        {"iem_cd": "A498400", "itg_bnc_qty": "100.0"},
        {"iem_cd": "498400", "itg_bnc_qty": 25},
        {"iem_cd": "TQQQ", "rsdl_qty": 80},
    ]
    assert kodex._balance_qty(rows) == 125
    page = kodex._block_rows({"Output_0": [_buy(12500, 500, 0, "1")]}, "Output_0")
    assert len(page) == 1
    assert kodex._block_rows({"Output_0": {"dca": 10}}, "Output_1") == []
    assert kodex._block_rows({"Output_0": {"dca": 10}}, "Output_0") == []
    single = {"itg_orr_no": 5, "iem_cd": "498400", "orr_qty": 1}
    assert kodex._block_rows({"Output_0": single}, "Output_0") == [single]


def test_state_roundtrip_and_blocked_paths():
    directory = tempfile.mkdtemp()
    path = os.path.join(directory, "state.json")
    os.environ["KODEX_CC_STATE_PATH"] = path
    state = kodex.fresh_state()
    state["rung"] = 1
    state["remaining"] = 600
    assert kodex.save_state(state) is True
    loaded = kodex.load_state()
    assert loaded["rung"] == 1
    assert loaded["remaining"] == 600
    assert loaded["seq"] == 1
    assert loaded["program"] == "kodex-cc"
    blocked = os.path.join(directory, ".ladder-state", "state.json")
    os.environ["KODEX_CC_STATE_PATH"] = blocked
    code, out = _capture(lambda: kodex.save_state(kodex.fresh_state()))
    assert code is False
    assert "ERROR unexpected" in out
    assert not os.path.exists(blocked)
    os.environ["KODEX_CC_STATE_PATH"] = os.path.join(directory, ".tqqq-state", "state.json")
    assert kodex.load_state()["rung"] == 0
    assert not os.path.exists(os.path.join(directory, ".tqqq-state", "state.json"))


def test_account_suffix_and_holiday_do_not_call_the_broker():
    os.environ.pop("NHPLUG_ACCOUNT_SUFFIX", None)
    payload = {
        "Output_0": [
            {"acct_type": "01", "acct_no": "201-02-111111"},
            {"acct_type": "01", "acct_no": "201-12-681235"},
        ]
    }
    assert kodex.resolve_account(payload) == ""
    os.environ["NHPLUG_ACCOUNT_SUFFIX"] = "201-12"
    assert kodex.resolve_account(payload) == "201-12-681235"
    os.environ["NHPLUG_ACCOUNT_SUFFIX"] = "201-99"
    assert kodex.resolve_account(payload) == ""

    def boom(*_args, **_kwargs):
        raise AssertionError("broker")

    gb._post_bearer = boom
    bot._now_kst = lambda: datetime(2026, 12, 31, 9, 5, tzinfo=bot.KST)
    os.environ.pop("NHPLUG_ACCOUNT_SUFFIX", None)
    os.environ.pop("KODEX_CC_START_RUNG", None)
    code, out = _capture(kodex.main)
    assert code == 0
    assert out.strip() == "skip: market holiday"
    assert "201-12-681235" not in out

    directory = tempfile.mkdtemp()
    os.environ["KODEX_CC_STATE_PATH"] = os.path.join(directory, "state.json")
    os.environ["KODEX_CC_START_RUNG"] = "3"
    code, out = _capture(kodex.main)
    assert code == 0
    assert "rung 3" in out
    assert "skip: market holiday" in out
    saved = kodex.load_state()
    assert saved["rung"] == 3 and saved["remaining"] == 800

    bot._now_kst = lambda: _NOW
    os.environ["KODEX_CC_START_RUNG"] = "9"
    code, out = _capture(kodex.main)
    assert code == 1
    assert out.strip() == "ERROR config"

    os.environ.pop("KODEX_CC_START_RUNG", None)
    os.environ.pop("NHPLUG_ACCOUNT_SUFFIX", None)
    code, out = _capture(kodex.main)
    assert code == 1
    assert out.strip() == "ERROR account not found"


def test_http_line_redacts_secrets():
    secret = "super-secret-token-value"
    gb._secrets.append(secret)
    try:
        _code, out = _capture(
            lambda: kodex._log_http(
                "cashBuy",
                400,
                {"rsp_cd": "E1", "rsp_msg": "rejected " + secret},
            )
        )
    finally:
        gb._secrets.remove(secret)
    assert secret not in out
    assert "ERROR http cashBuy" in out
    assert "rsp_cd E1" in out


def test_workflow_is_separate():
    root = os.path.dirname(os.path.abspath(__file__))
    text = open(
        os.path.join(root, ".github/workflows/kodex-cc-ladder.yml"), encoding="utf-8"
    ).read()
    assert "issue_comment:" in text
    assert "types: [created]" in text
    assert text.count("github.event.comment.body == 'kodex'") == 2
    assert "startsWith(github.event.comment.body, 'kodex')" not in text
    assert "github.event.issue.number == 18" in text
    assert "contains(github.event.issue.labels.*.name, 'ladder-kick')" in text
    assert "github.repository_owner" in text
    assert "pull_request" in text
    assert "github.event_name != 'issue_comment'" in text
    assert "&& 'kodex-cc-ladder'" in text
    assert "kodex-skip-" in text
    assert 'default: ""' in text
    assert "github.event_name == 'workflow_dispatch' && inputs.start_rung" in text
    assert "sleep 30" in text
    assert "restore_token.py" in text
    # The other comment commands are a different word, so they do not
    # select this job. kodex does not select theirs.
    for command in ("kick", "reset", "cancel-dup", "tqqq-reset", "soxl-rebuild"):
        assert command != "kodex"
        assert not command.startswith("kodex")
        assert not "kodex".startswith(command)
    for cron in (
        '"5 0 * * 1-5"',
        '"7 1 * * 1-5"',
        '"37 2 * * 1-5"',
        '"7 4 * * 1-5"',
        '"37 5 * * 1-5"',
        '"17 6 * * 1-5"',
    ):
        assert cron in text
    assert text.count("cron:") == 6
    assert "cancel-in-progress: false" in text
    assert "vars.KODEX_CC_LIVE" in text
    assert 'NHPLUG_ACCOUNT_SUFFIX: "201-12"' in text
    assert "path: .kodex-cc-state" in text
    assert "name: kodex-cc-state" in text
    assert "restore_kodex_cc_state.py" in text
    assert "cache-mode: write" in text
    assert "kodex_cc_bot.py" in text
    assert "ladder-bot" not in text
    assert "path: .ladder-state" not in text
    assert "LADDER_MODE" not in text
    for name in (
        "ladder-intraday.yml",
        "ladder-reset.yml",
        "ladder-adjust.yml",
        "ladder-cancel-dup.yml",
        "ladder-dryrun.yml",
        "tqqq-exception.yml",
    ):
        other = open(os.path.join(root, ".github/workflows", name), encoding="utf-8").read()
        assert "KODEX_CC" not in other
        assert "498400" not in other
        assert "kodex_cc_bot" not in other
        assert "github.event.comment.body == 'kodex'" not in other
    soxl = open(
        os.path.join(root, ".github/workflows/soxl-rebuild.yml"), encoding="utf-8"
    ).read()
    assert "github.event.comment.body == 'kodex'" not in soxl
    # kodex is not a prefix of those commands, and none of their
    # comment filters is a prefix of kodex, so the commands stay apart.
    for name in (
        "ladder-intraday.yml",
        "ladder-reset.yml",
        "ladder-cancel-dup.yml",
        "tqqq-exception.yml",
        "soxl-rebuild.yml",
    ):
        other = open(os.path.join(root, ".github/workflows", name), encoding="utf-8").read()
        prefixes = re.findall(
            r"startsWith\(github\.event\.comment\.body, '([^']+)'\)", other
        )
        assert prefixes, name
        for prefix in prefixes:
            assert not "kodex".startswith(prefix), (name, prefix)
            assert not prefix.startswith("kodex"), (name, prefix)
    for name in (
        "ladder-intraday.yml",
        "ladder-reset.yml",
        "ladder-adjust.yml",
        "ladder-cancel-dup.yml",
    ):
        other = open(os.path.join(root, ".github/workflows", name), encoding="utf-8").read()
        assert "NHPLUG_ACCOUNT_SUFFIX" not in other
    readme = open(os.path.join(root, "README.md"), encoding="utf-8").read()
    assert "498400" in readme
    assert "KODEX_CC_LIVE" in readme
    assert "15:20" in readme
    assert "\nkodex\n" in readme
    assert "no issue comment" not in readme


def test_main_dry_inquires_and_does_not_order():
    """A dry run may read the book. It must not call cashBuy or cancel."""
    directory = tempfile.mkdtemp()
    os.environ["KODEX_CC_STATE_PATH"] = os.path.join(directory, "state.json")
    token_path = os.path.join(directory, "token.json")
    os.environ["NHPLUG_TOKEN_PATH"] = token_path
    os.environ["NHPLUG_ACCOUNT_SUFFIX"] = "201-12"
    os.environ["NHPLUG_APP_KEY"] = "k" * 8
    os.environ["NHPLUG_APP_SECRET"] = "s" * 8
    os.environ["KODEX_CC_LIVE"] = "off"
    os.environ.pop("KODEX_CC_START_RUNG", None)
    with open(token_path, "w", encoding="utf-8") as handle:
        json.dump({"access_token": "t" * 24, "expires_at": 9999999999}, handle)
    old_token_path = bot._TOKEN_PATH
    old_issue = gb._issue_token
    bot._TOKEN_PATH = token_path
    bot._now_kst = lambda: _NOW
    urls = []

    def post(url, body, headers):
        urls.append(url)
        if url.endswith("/cashBuy") or url.endswith("/cancel"):
            raise AssertionError(url)
        if url.endswith("/n2/acctinfo"):
            return 200, {}, {
                "rsp_cd": "00000",
                "rsp_msg": "완료",
                "Output_0": [{"acct_type": "01", "acct_no": "201-12-681235"}],
            }
        if "dailyOrderExecution" in url or url.endswith("/balance"):
            payload = {"rsp_cd": "00000", "rsp_msg": "조회가 완료되었습니다."}
            if url.endswith("/balance"):
                payload["Output_0"] = {"dca": 1}
                payload["Output_1"] = [{"iem_cd": "498400", "itg_bnc_qty": 0}]
            else:
                payload["Output_0"] = []
            return 200, {"cts_flag": "N"}, payload
        raise AssertionError(url)

    gb._post_bearer = post
    try:
        code, out = _capture(kodex.main)
    finally:
        bot._TOKEN_PATH = old_token_path
        gb._issue_token = old_issue
    assert code == 0, out
    assert "201-12-681235" not in out
    assert "t" * 24 not in out
    assert out == (
        "OPEN balance 498400 qty 0\n"
        "OPEN 498400 none\n"
        "ORDER 498400 BUY 12500 qty 500 dry\n"
        "OK dry\n"
    )
    assert any("dailyOrderExecution" in url for url in urls)
    assert any(url.endswith("/balance") for url in urls)
    assert not any(url.endswith("/cashBuy") or url.endswith("/cancel") for url in urls)
    saved = json.load(open(os.environ["KODEX_CC_STATE_PATH"], encoding="utf-8"))
    assert saved["rung"] == 0 and saved["remaining"] == 500 and saved["order_no"] == ""

    os.environ["KODEX_CC_LIVE"] = "on"
    urls.clear()

    def post_live(url, body, headers):
        urls.append(url)
        if url.endswith("/cancel"):
            raise AssertionError("cancel")
        if url.endswith("/n2/acctinfo"):
            return post(url, body, headers)
        if "dailyOrderExecution" in url or url.endswith("/balance"):
            return post(url, body, headers)
        if "buyableQuantity" in url:
            return 200, {}, {"rsp_msg": "완료", "Output_0": {"csh_orr_pbl_qty": 500}}
        if url.endswith("/cashBuy"):
            sent = json.loads(body.decode("utf-8"))
            assert sent["Input_0"]["iem_cd"] == "498400"
            assert sent["Input_0"]["nmn_pr_tp_cd"] == "01"
            assert sent["Input_0"]["orr_cnd_dit_cd"] == "00"
            assert sent["Input_0"]["rmt_mkt_cd"] == "KRX"
            assert sent["Input_0"]["sor_mkt_sli_yn"] == "N"
            assert sent["Input_0"]["orr_pr"] == 12500
            assert sent["Input_0"]["orr_qty"] == 500
            return 200, {}, {"rsp_msg": "완료", "Output_0": {"mkt_orr_no": 321}}
        raise AssertionError(url)

    gb._post_bearer = post_live
    bot._TOKEN_PATH = token_path
    try:
        code, out = _capture(kodex.main)
    finally:
        bot._TOKEN_PATH = old_token_path
        gb._issue_token = old_issue
    assert code == 0, out
    assert "ORDER 498400 BUY 12500 qty 500 placed" in out
    assert "OK live" in out
    assert "201-12-681235" not in out
    assert any(url.endswith("/cashBuy") for url in urls)
    assert not any(url.endswith("/cancel") for url in urls)
    saved = json.load(open(os.environ["KODEX_CC_STATE_PATH"], encoding="utf-8"))
    assert saved["order_no"] == "321"
    assert saved["order_qty"] == 500
    assert saved["remaining"] == 500


def test_restore_does_not_touch_ladder_state():
    old = (restore._PATH, restore._NAME, restore._WORKFLOWS)
    directory = tempfile.mkdtemp()
    os.environ["KODEX_CC_STATE_PATH"] = os.path.join(directory, "missing.json")
    saved_env = {}
    for name in ("GITHUB_TOKEN", "GITHUB_REPOSITORY"):
        saved_env[name] = os.environ.pop(name, None)
    try:
        code, out = _capture(restore_kodex.main)
    finally:
        for name, value in saved_env.items():
            if value is not None:
                os.environ[name] = value
    assert code == 0
    assert "OK none" in out
    assert restore._PATH == old[0]
    assert restore._NAME == old[1]
    assert restore._WORKFLOWS == old[2]
    blocked = os.path.join(directory, ".ladder-state", "state.json")
    os.environ["KODEX_CC_STATE_PATH"] = blocked
    code, out = _capture(restore_kodex.main)
    assert code == 0
    assert "OK none" in out
    assert not os.path.exists(blocked)


def main():
    names = (
        "KODEX_CC_LIVE",
        "KODEX_CC_START_RUNG",
        "KODEX_CC_STATE_PATH",
        "NHPLUG_ACCOUNT_SUFFIX",
        "NHPLUG_APP_KEY",
        "NHPLUG_APP_SECRET",
        "NHPLUG_TOKEN_PATH",
    )
    saved = {name: os.environ.get(name) for name in names}
    try:
        test_rungs_and_fresh_state()
        test_code_and_hours()
        test_regular_session_guard()
        test_krx_closed_code_is_a_skip()
        test_partial_fill_reduces_remaining_and_holds_open_order()
        test_partial_then_expired_places_the_remainder()
        test_full_fill_advances_and_places_the_next_rung_before_cutoff()
        test_last_rung_stops()
        test_other_orders_are_not_fills_and_not_cancels()
        test_number_fallback_is_one_row_only()
        test_adopt_does_not_double_count()
        test_override_cancels_only_our_domestic_order()
        test_dry_run_places_nothing_and_live_places_once()
        test_live_cancel_then_place_and_a_failed_cancel_sends_nothing()
        test_order_bodies_and_buyable_gate()
        test_balance_and_rows_ignore_other_names()
        test_state_roundtrip_and_blocked_paths()
        test_account_suffix_and_holiday_do_not_call_the_broker()
        test_http_line_redacts_secrets()
        test_workflow_is_separate()
        test_main_dry_inquires_and_does_not_order()
        test_restore_does_not_touch_ladder_state()
        print("OK kodex")
    finally:
        bot._now_kst = _ORIG_NOW
        gb._post_bearer = _ORIG_POST
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.stdout = sys.__stdout__
        raise
