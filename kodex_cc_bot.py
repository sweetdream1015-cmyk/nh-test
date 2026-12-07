"""Ladder buys for KODEX 200 target weekly covered call (KRX 498400).

One domestic limit buy at a time, on the type-01 account whose number
contains 201-12. Rungs, in order:

    12500 x 500
    11300 x 600
    10300 x 700
     9400 x 800
     8600 x 900
     7900 x 1000

A partial fill reduces the remaining quantity of the current rung. A
full fill advances to the next rung. The next buy is sent only during
the KRX regular session, 09:00 KST inclusive and before 15:20 KST.
Before the open, and from the closing auction on, the bot records
fills and does not send a buy. After the last rung fills, the bot stops.

KRX day orders expire at the close. There is no GTC, so a rung that is
still open is left alone and a rung with nothing working is placed
again on the next trading day.

This does not cancel, modify, or replace overseas orders. The only
cancel it sends is a domestic cancel for 498400, and only for an order
number this bot stored. Live orders require KODEX_CC_LIVE=on. Any other
value is a dry run: inquiries still run, and the order endpoints are
not called.

NHPLUG_ACCOUNT_SUFFIX must be 201-12. The kodex workflow is the only
place that sets it for this bot. A missing or ambiguous account prints
"ERROR account not found" and places nothing.
"""

import os
import time
from datetime import date, datetime
from decimal import Decimal

import gb_readonly_check as gb
import ladder_bot as bot

# (limit KRW, shares). Index 0 is the first buy.
RUNGS = (
    (12500, 500),
    (11300, 600),
    (10300, 700),
    (9400, 800),
    (8600, 900),
    (7900, 1000),
)
CODE = "498400"
PROGRAM = "kodex-cc"
_SUFFIX = "20112"
# Regular session is 09:00 KST inclusive. The closing auction starts
# at 15:20 KST, and a new buy is not sent then or before the open.
_OPEN = 9 * 60
_CUTOFF = 15 * 60 + 20
# NH rsp_cd when KRX is not in a trading session.
_KRX_CLOSED_CD = "23962"
_KRX_CLOSED = object()

# Weekday KRX closures for 2026 and 2027, including the exchange's
# year-end close on Dec 31. Weekends are closed separately.
# 2026 dates follow the Korea Exchange owl-disclosure calendar
# (Seollal, Independence Movement Day substitute, Labor Day, Buddha's
# Birthday substitute, the June 3 local election, Liberation Day
# substitute, Chuseok, National Foundation Day substitute, Hangul Day,
# Christmas, and the Dec 31 close). 2027 dates follow the same rules:
# public holidays and their substitutes, plus Dec 31.
_HOLIDAYS = frozenset(
    (
        date(2026, 1, 1),
        date(2026, 2, 16),
        date(2026, 2, 17),
        date(2026, 2, 18),
        date(2026, 3, 2),
        date(2026, 5, 1),
        date(2026, 5, 5),
        date(2026, 5, 25),
        date(2026, 6, 3),
        date(2026, 8, 17),
        date(2026, 9, 24),
        date(2026, 9, 25),
        date(2026, 10, 5),
        date(2026, 10, 9),
        date(2026, 12, 25),
        date(2026, 12, 31),
        date(2027, 1, 1),
        date(2027, 2, 8),
        date(2027, 2, 9),
        date(2027, 3, 1),
        date(2027, 5, 3),
        date(2027, 5, 5),
        date(2027, 5, 13),
        date(2027, 7, 19),
        date(2027, 8, 16),
        date(2027, 9, 14),
        date(2027, 9, 15),
        date(2027, 9, 16),
        date(2027, 10, 4),
        date(2027, 10, 11),
        date(2027, 12, 27),
        date(2027, 12, 31),
    )
)

EXEC_URL = gb.LIVE + "/krstock/inquiry/v1/dailyOrderExecution"
BALANCE_URL = gb.LIVE + "/krstock/inquiry/v1/balance"
BUYABLE_URL = gb.LIVE + "/krstock/inquiry/v1/buyableQuantity"
BUY_URL = gb.LIVE + "/krstock/order/v1/cashBuy"
CANCEL_URL = gb.LIVE + "/krstock/order/v1/cancel"


def _state_path():
    return os.environ.get("KODEX_CC_STATE_PATH", ".kodex-cc-state/state.json")


def _blocked(path):
    text = path.replace("\\", "/")
    return (
        "ladder-state" in text
        or ".tqqq-state" in text
        or text.rstrip("/").endswith(".ladder-state/state.json")
    )


def _as_kst(now):
    if isinstance(now, datetime):
        if now.tzinfo is None:
            return now.replace(tzinfo=bot.KST)
        return now.astimezone(bot.KST)
    return bot._now_kst()


def _day(now):
    return _as_kst(now).date()


def _day_text(now):
    return _as_kst(now).strftime("%Y%m%d")


def market_closed(now):
    """Weekend or a hardcoded KRX holiday. No orders and no inquiries."""
    day = _day(now)
    if day.weekday() >= 5:
        return True
    return day in _HOLIDAYS


def _minutes(now):
    clock = _as_kst(now)
    return clock.hour * 60 + clock.minute


def session_skip(now):
    """Skip line outside 09:00 to 15:20 KST, or None while that session is open.

    09:00 is open. 15:20 is the closing auction and is closed. Weekends
    and holidays are market_closed, which main handles before this.
    """
    minutes = _minutes(now)
    if minutes < _OPEN:
        return "skip: before 09:00"
    if minutes >= _CUTOFF:
        return "skip: after 15:20"
    return None


def before_cutoff(now):
    """True when a new day order may still be sent.

    The regular session is 09:00 KST inclusive and ends at 15:20 KST.
    """
    return session_skip(now) is None


def _live():
    return os.environ.get("KODEX_CC_LIVE") == "on"


def _override():
    """Rung index from KODEX_CC_START_RUNG, None when unset, or "bad"."""
    raw = os.environ.get("KODEX_CC_START_RUNG", "")
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if not text.isdigit():
        return "bad"
    value = int(text)
    if value < 0 or value >= len(RUNGS):
        return "bad"
    return value


def _suffix_ok():
    return gb._account_suffix() == _SUFFIX


def fresh_state():
    return {
        "version": 1,
        "program": PROGRAM,
        "rung": 0,
        "remaining": RUNGS[0][1],
        "order_no": "",
        "order_date": "",
        "order_qty": 0,
        "order_filled": 0,
        "cancel_no": "",
        "done": False,
        "seq": 0,
        "saved_at": 0,
    }


def _nn_int(value, default):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return default
    return value


def _text_no(value):
    """Digit order number, or "" when it is not one."""
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, int):
        if value < 0:
            return ""
        return str(value)
    if isinstance(value, float):
        if value < 0 or not value.is_integer():
            return ""
        return str(int(value))
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text or not text.isdigit():
        return ""
    return str(int(text))


def _date_text(value):
    if isinstance(value, str) and len(value) == 8 and value.isdigit():
        return value
    return ""


def clean_state(state):
    """A complete state dict. A foreign or broken file becomes rung 0."""
    if not isinstance(state, dict) or state.get("program") != PROGRAM:
        return fresh_state()
    rung = state.get("rung")
    if isinstance(rung, bool) or not isinstance(rung, int) or rung < 0 or rung > len(RUNGS):
        return fresh_state()
    done = state.get("done") is True or rung >= len(RUNGS)
    if done:
        cleaned = fresh_state()
        cleaned["rung"] = len(RUNGS)
        cleaned["remaining"] = 0
        cleaned["done"] = True
        cleaned["seq"] = _nn_int(state.get("seq"), 0)
        cleaned["saved_at"] = _nn_int(state.get("saved_at"), 0)
        cleaned["cancel_no"] = _text_no(state.get("cancel_no"))
        return cleaned
    cap = RUNGS[rung][1]
    remaining = _nn_int(state.get("remaining"), cap)
    if remaining > cap:
        remaining = cap
    order_qty = _nn_int(state.get("order_qty"), 0)
    order_filled = _nn_int(state.get("order_filled"), 0)
    if order_qty and order_filled > order_qty:
        order_filled = order_qty
    seq = _nn_int(state.get("seq"), 0)
    saved = _nn_int(state.get("saved_at"), 0)
    return {
        "version": 1,
        "program": PROGRAM,
        "rung": rung,
        "remaining": remaining,
        "order_no": _text_no(state.get("order_no")),
        "order_date": _date_text(state.get("order_date")),
        "order_qty": order_qty,
        "order_filled": order_filled,
        "cancel_no": _text_no(state.get("cancel_no")),
        "done": False,
        "seq": seq,
        "saved_at": saved,
    }


def load_state():
    path = _state_path()
    if _blocked(path):
        return fresh_state()
    data = bot._load_json(path)
    if not isinstance(data, dict):
        return fresh_state()
    return clean_state(data)


def save_state(state):
    path = _state_path()
    if _blocked(path):
        print("ERROR unexpected")
        return False
    stamped = clean_state(state)
    stamped["saved_at"] = int(time.time())
    stamped["seq"] = stamped["seq"] + 1
    bot._save_json(path, stamped)
    state.clear()
    state.update(stamped)
    return True


def _whole(value):
    """Whole number, or None. Rejects fractions and non-numbers."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not value.is_integer():
            return None
        return int(value)
    if isinstance(value, str):
        text = value.strip().replace(",", "")
        if not text:
            return None
        try:
            number = Decimal(text)
        except Exception:
            return None
        if number != number.to_integral_value():
            return None
        return int(number)
    return None


def is_code(value):
    """True for KRX 498400, including a leading letter or trailing .0."""
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, int):
        return value == 498400
    if isinstance(value, float):
        return value.is_integer() and int(value) == 498400
    if not isinstance(value, str):
        return False
    text = value.strip()
    if text[:1].isalpha():
        text = text[1:].strip()
    head = text.split(".", 1)[0]
    digits = "".join(ch for ch in head if ch.isdigit())
    return digits == CODE


def _row_numbers(row):
    found = []
    if not isinstance(row, dict):
        return found
    for key in ("itg_orr_no", "org_itg_orr_no", "mkt_orr_no", "org_mkt_orr_no"):
        number = _text_no(row.get(key))
        if number and number not in found:
            found.append(number)
    return found


def _is_buy(row):
    """True buy, False sell, None when the row does not say."""
    if not isinstance(row, dict):
        return None
    name = row.get("sby_dit_cd_nm")
    if isinstance(name, str) and name.strip():
        if "매도" in name:
            return False
        if "매수" in name:
            return True
        return False
    code = row.get("sby_dit_cd")
    if isinstance(code, bool) or code is None:
        return None
    text = str(code).strip()
    if text == "2":
        return True
    if text == "1":
        return False
    return None


def _price_of(row):
    if not isinstance(row, dict):
        return None
    return _whole(row.get("orr_pr"))


def _ny(row):
    qty = _whole(row.get("ny_cns_qty")) if isinstance(row, dict) else None
    if qty is None or qty < 0:
        return 0
    return qty


def _open_buy(row):
    return (
        isinstance(row, dict)
        and is_code(row.get("iem_cd"))
        and _is_buy(row) is True
        and _ny(row) > 0
    )


def _open_number(rows, number):
    if not number:
        return False
    for row in rows or []:
        if not isinstance(row, dict) or not is_code(row.get("iem_cd")):
            continue
        if _is_buy(row) is False:
            continue
        if _ny(row) <= 0:
            continue
        if number in _row_numbers(row):
            return True
    return False


def _our_open(rows, state):
    number = state.get("order_no") or ""
    if not number:
        return None
    found = None
    for row in rows or []:
        if not _open_buy(row):
            continue
        if number not in _row_numbers(row):
            continue
        if found is None or _ny(row) > _ny(found):
            found = row
    return found


def _best_fill(rows, state):
    """The execution row for this bot's current order.

    Prefer a matching order number. Otherwise use the single 498400 buy
    at this rung's price and original quantity. Several candidates with
    no number match are ignored, so two identical orders are not summed.
    """
    number = state.get("order_no") or ""
    if not number and not state.get("order_qty"):
        return None
    if state.get("done") or state.get("rung") is None or state["rung"] >= len(RUNGS):
        return None
    price = RUNGS[state["rung"]][0]
    numbered = []
    fallback = []
    for row in rows or []:
        if not isinstance(row, dict) or not is_code(row.get("iem_cd")):
            continue
        side = _is_buy(row)
        if side is False:
            continue
        if number and number in _row_numbers(row):
            numbered.append(row)
            continue
        if side is not True:
            continue
        if _price_of(row) != price:
            continue
        if _whole(row.get("orr_qty")) != state.get("order_qty"):
            continue
        fallback.append(row)
    pool = numbered if numbered else (fallback if len(fallback) == 1 else [])
    if not pool:
        return None

    def _filled(row):
        qty = _whole(row.get("tot_cns_qty"))
        if qty is None or qty < 0:
            return 0
        return qty

    return max(pool, key=_filled)


def _clear_order(state):
    state["order_no"] = ""
    state["order_date"] = ""
    state["order_qty"] = 0
    state["order_filled"] = 0


def _advance(state, open_rows):
    prev = state.get("order_no") or ""
    if prev and _open_number(open_rows, prev):
        state["cancel_no"] = prev
    _clear_order(state)
    state["rung"] = state["rung"] + 1
    if state["rung"] >= len(RUNGS):
        state["done"] = True
        state["rung"] = len(RUNGS)
        state["remaining"] = 0
        return
    state["remaining"] = RUNGS[state["rung"]][1]


def _consume(state, rows, open_rows, fills):
    """Apply new shares filled on the current order. One rung at most."""
    if state.get("done") or not state.get("order_no"):
        return
    if state["rung"] >= len(RUNGS):
        return
    match = _best_fill(rows, state)
    if match is None:
        return
    filled = _whole(match.get("tot_cns_qty"))
    if filled is None or filled < 0:
        filled = 0
    if state.get("order_qty"):
        filled = min(filled, state["order_qty"])
    already = state.get("order_filled") or 0
    if filled <= already:
        return
    take = min(filled - already, state["remaining"])
    if take <= 0:
        return
    price = RUNGS[state["rung"]][0]
    state["remaining"] -= take
    state["order_filled"] = already + take
    fills.append((price, take, state["remaining"]))
    if state["remaining"] <= 0:
        _advance(state, open_rows)


def _adopt(state, open_rows, today):
    """Remember one open 498400 buy that matches this rung.

    Used when a place succeeded and the order number was not saved.
    The order this run already decided to cancel is not adopted.
    """
    if state.get("done") or state.get("order_no") or state["rung"] >= len(RUNGS):
        return
    price, full = RUNGS[state["rung"]]
    skip = state.get("cancel_no") or ""
    matches = []
    for row in open_rows or []:
        if not _open_buy(row) or _price_of(row) != price:
            continue
        numbers = _row_numbers(row)
        if skip and skip in numbers:
            continue
        book = _whole(row.get("orr_qty"))
        if book is None or book <= 0 or book > full:
            continue
        if not numbers:
            continue
        matches.append(row)
    if len(matches) != 1:
        return
    row = matches[0]
    book = _whole(row.get("orr_qty"))
    remaining = state["remaining"]
    if book < remaining:
        return
    state["order_no"] = _row_numbers(row)[0]
    state["order_qty"] = book
    state["order_filled"] = book - remaining
    if not state.get("order_date"):
        state["order_date"] = today


def _same_price_block(open_rows, state):
    """Open 498400 buys at the current price, other than a pending cancel."""
    if state.get("done") or state["rung"] >= len(RUNGS):
        return False
    price = RUNGS[state["rung"]][0]
    skip = state.get("cancel_no") or ""
    ours = state.get("order_no") or ""
    for row in open_rows or []:
        if not _open_buy(row) or _price_of(row) != price:
            continue
        numbers = _row_numbers(row)
        if ours and ours in numbers:
            continue
        if skip and skip in numbers:
            continue
        return True
    return False


def apply_override(state, rung):
    """Start `rung` at its full quantity. The previous order is cancelled later."""
    prev = state.get("order_no") or state.get("cancel_no") or ""
    state["rung"] = rung
    state["remaining"] = RUNGS[rung][1]
    state["done"] = False
    _clear_order(state)
    state["cancel_no"] = prev
    return state


def plan(state, fill_rows, open_rows, now, override=None):
    """Decide the cancel and the one buy for this pass. Does not call the broker.

    `open_rows` is today's open domestic book only. Yesterday's expired
    day order is not open, even if its inquiry still shows a quantity.
    """
    state = clean_state(state)
    fills = []
    if override is not None:
        apply_override(state, override)
    if (
        not state["done"]
        and state["remaining"] <= 0
        and (state["order_qty"] or state["order_filled"])
    ):
        _advance(state, open_rows)
    if not state["done"]:
        _consume(state, fill_rows, open_rows, fills)
        # A dispatch that moves the rung does not take over an order it
        # did not place. Adoption is only for a buy this bot sent and
        # then failed to record.
        if override is None and not state["done"] and not state["order_no"]:
            _adopt(state, open_rows, _day_text(now))
            _consume(state, fill_rows, open_rows, fills)
    waiting = False
    place = None
    if not state["done"] and state["rung"] < len(RUNGS):
        price = RUNGS[state["rung"]][0]
        ours = _our_open(open_rows, state)
        if ours is not None and _price_of(ours) != price:
            state["cancel_no"] = state["order_no"]
            _clear_order(state)
            ours = None
        blocked = _same_price_block(open_rows, state)
        if ours is None and not blocked and state["remaining"] > 0:
            if before_cutoff(now):
                place = (price, state["remaining"])
            else:
                waiting = True
    cancel_no = state.get("cancel_no") or ""
    if cancel_no and not _open_number(open_rows, cancel_no):
        cancel_no = ""
        state["cancel_no"] = ""
    return {
        "state": state,
        "fills": fills,
        "place": place,
        "cancel_no": cancel_no,
        "waiting": waiting,
        "done": state["done"],
    }


def query_dates(state, today):
    """Today, plus the stored order date when that order is from another day."""
    dates = []
    for value in (today, state.get("order_date") if isinstance(state, dict) else ""):
        if isinstance(value, str) and len(value) == 8 and value.isdigit() and value not in dates:
            dates.append(value)
    if not dates and isinstance(today, str):
        dates.append(today)
    return dates


def buy_body(account, price, qty):
    """Limit buy, ordinary price, no IOC/FOK, KRX only."""
    return {
        "act_no": account,
        "iem_cd": CODE,
        "orr_qty": int(qty),
        "orr_pr": int(price),
        "nmn_pr_tp_cd": "01",
        "orr_cnd_dit_cd": "00",
        "ssl_nmn_pr_dit_cd": "00",
        "rmt_mkt_cd": "KRX",
        "sor_mkt_sli_yn": "N",
    }


def cancel_body(account, order_no):
    """Full cancel of one domestic order. The caller checked code 498400."""
    return {
        "act_no": account,
        "org_mkt_orr_no": int(order_no),
        "all_pat_dit_cd": "1",
        "iem_cd": CODE,
    }


def buyable_body(account, price):
    return {
        "ost_dit_cd": "1",
        "act_no": account,
        "iem_cd": CODE,
        "nmn_pr_tp_cd": "01",
        "orr_pr": int(price),
    }


def balance_body(account):
    return {
        "act_no": account,
        "bnc_bse_cd": "1",
        "ltg_aot_dit_cd": "1",
        "aet_bse": "1",
        "qut_dit_cd": "KRX",
        "aly_qut_cd": "1",
    }


def execution_body(account, day, unexecuted):
    return {
        "orr_dt": day,
        "act_no": account,
        "orr_mkt_cd": "00",
        "ost_cns_dit": "2" if unexecuted else "0",
    }


def _log_http(name, status, payload):
    body = payload if isinstance(payload, dict) else {}
    rsp_cd, rsp_msg = gb._rsp(body)
    status_text = "none" if status is None else str(status)
    print(
        "ERROR http %s status %s rsp_cd %s rsp_msg %s"
        % (name, status_text, rsp_cd or "none", rsp_msg or "none")
    )


def _block_rows(payload, block):
    """Order or holding dicts. None when the block is an unexpected type.

    A missing block is an empty page. The balance aggregate object is
    not a holding row.
    """
    if not isinstance(payload, dict):
        return None
    if block not in payload:
        return []
    value = payload.get(block)
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    if isinstance(value, dict):
        if "itg_orr_no" in value or (
            "iem_cd" in value and "orr_qty" in value and "dca" not in value
        ):
            return [value]
        return []
    if value is None:
        return []
    return None


def _paged(name, url, body, block):
    rows = []
    prev = None
    cts = ""
    flag = ""
    for _ in range(30):
        extra = {}
        if cts:
            extra["cts"] = cts
            if flag:
                extra["cts_flag"] = flag
        status, headers, payload = gb._post_bearer(url, gb._json_body(body), extra)
        if status is None or status != 200 or not isinstance(payload, dict):
            _log_http(name, status, payload if isinstance(payload, dict) else {})
            return None
        page = _block_rows(payload, block)
        if page is None:
            _log_http(name, status, payload)
            return None
        new_cts = headers.get("cts", "").strip() if isinstance(headers, dict) else ""
        new_flag = headers.get("cts_flag", "").strip() if isinstance(headers, dict) else ""
        if prev is not None and new_cts and new_cts == prev:
            return rows
        rows.extend(page)
        rsp_cd, rsp_msg = gb._rsp(payload)
        if not gb._needs_next(new_flag, new_cts, rsp_cd, prev):
            if new_flag.upper() == "Y" and not new_cts:
                _log_http(name, status, payload)
                return None
            if rsp_cd in gb._CONTINUE and not new_cts and new_flag.upper() != "N":
                _log_http(name, status, payload)
                return None
            missing = block not in payload
            if missing and not rows and not gb._empty_ok(rsp_msg):
                if block == "Output_1" and isinstance(payload.get("Output_0"), dict):
                    return rows
                _log_http(name, status, payload)
                return None
            return rows
        prev = new_cts
        cts = new_cts
        flag = new_flag
    _log_http(name, None, {})
    return None


def _balance_qty(rows):
    total = 0
    for row in rows or []:
        if not isinstance(row, dict) or not is_code(row.get("iem_cd")):
            continue
        qty = _whole(row.get("itg_bnc_qty"))
        if qty is None or qty <= 0:
            qty = _whole(row.get("rsdl_qty"))
        if qty is not None and qty > 0:
            total += qty
    return total


def _krx_closed(payload):
    """True for broker code 23962, KRX is not open for trading."""
    if not isinstance(payload, dict):
        return False
    raw = payload.get("rsp_cd")
    if raw == 23962:
        return True
    code, _msg = gb._rsp(payload)
    return code == _KRX_CLOSED_CD


def _post_object(name, url, body):
    status, _headers, payload = gb._post_bearer(url, gb._json_body(body), {})
    if _krx_closed(payload):
        return _KRX_CLOSED
    if status != 200 or not isinstance(payload, dict):
        _log_http(name, status, payload if isinstance(payload, dict) else {})
        return None
    block = payload.get("Output_0")
    if isinstance(block, dict):
        return block
    _rsp_cd, rsp_msg = gb._rsp(payload)
    if gb._empty_ok(rsp_msg):
        return {}
    _log_http(name, status, payload)
    return None


def fetch_book(account, state, today):
    """Executions, today's open 498400-relevant book, and the 498400 balance.

    None when an inquiry fails. The caller then places nothing.
    """
    fill_rows = []
    today_rows = []
    for day in query_dates(state, today):
        rows = _paged(
            "dailyOrderExecution",
            EXEC_URL,
            execution_body(account, day, False),
            "Output_0",
        )
        if rows is None:
            return None
        fill_rows.extend(rows)
        if day == today:
            today_rows = rows
    unexecuted = _paged(
        "dailyOrderExecution",
        EXEC_URL,
        execution_body(account, today, True),
        "Output_0",
    )
    if unexecuted is None:
        return None
    balance = _paged("balance", BALANCE_URL, balance_body(account), "Output_1")
    if balance is None:
        return None
    open_rows = []
    seen = set()
    for row in list(today_rows) + list(unexecuted):
        if not _open_buy(row):
            continue
        key = (_row_numbers(row)[:1] or [""])[0]
        mark = (key, _price_of(row), _ny(row), _whole(row.get("orr_qty")))
        if mark in seen:
            continue
        seen.add(mark)
        open_rows.append(row)
    return fill_rows, open_rows, _balance_qty(balance)


def _enough_cash(block, qty):
    if not isinstance(block, dict):
        return False
    have = _whole(block.get("csh_orr_pbl_qty"))
    if have is None:
        return False
    return have >= qty


def _order_block_no(block):
    if not isinstance(block, dict):
        return ""
    return _text_no(block.get("mkt_orr_no"))


def _log_open(open_rows, done):
    shown = [row for row in open_rows or [] if _open_buy(row)]
    if done and not shown:
        print("OPEN 498400 done")
        return
    if not shown:
        print("OPEN 498400 none")
        return
    for row in shown:
        price = _price_of(row)
        price_text = str(price) if price is not None else "0"
        number = (_row_numbers(row)[:1] or [""])[0]
        line = "OPEN 498400 BUY %s qty %s" % (price_text, _ny(row))
        if number:
            line += " no " + number
        print(line)


def _log_fills(fills):
    for price, qty, remaining in fills:
        print("FILL 498400 %s qty %s remaining %s" % (price, qty, remaining))


def run_once(state, fill_rows, open_rows, balance_qty, now, live, override=None, place=None, cancel=None):
    """Apply fills, then cancel and place at most one buy.

    `place(price, qty)` returns ("ok", order_no), ("short", ""),
    ("closed", ""), or ("reject", ""). `cancel(order_no)` returns True
    on success, "closed" when the broker reports KRX is shut, or False.
    Neither is called when `live` is false.
    """
    result = plan(state, fill_rows, open_rows, now, override)
    current = result["state"]
    print("OPEN balance 498400 qty %s" % (balance_qty,))
    _log_open(open_rows, result["done"])
    _log_fills(result["fills"])
    # Before the open, do not call cancel or cash buy. At or after 15:20
    # a resting cancel is still sent, matching the previous cutoff.
    early = session_skip(now) == "skip: before 09:00"
    closed = False
    if result["cancel_no"] and not early:
        if not live:
            print("CANCEL 498400 no %s dry" % (result["cancel_no"],))
        else:
            outcome = False
            if cancel is not None:
                outcome = cancel(result["cancel_no"])
            if outcome == "closed":
                closed = True
            elif outcome is not True:
                print("ERROR reject")
                return 1, current
            else:
                print("CANCEL 498400 no %s placed" % (result["cancel_no"],))
                current["cancel_no"] = ""
    if early:
        print("skip: before 09:00")
    elif closed:
        print("skip: KRX closed")
    elif result["waiting"]:
        print(session_skip(now) or "skip: after 15:20")
    if result["place"] and not closed and not early:
        price, qty = result["place"]
        if not live:
            print("ORDER 498400 BUY %s qty %s dry" % (price, qty))
        else:
            kind, number = ("reject", "")
            if place is not None:
                kind, number = place(price, qty)
            if kind == "short":
                print("ERROR buyable short")
                return 1, current
            if kind == "closed":
                print("skip: KRX closed")
            elif kind != "ok" or not number:
                print("ERROR reject")
                return 1, current
            else:
                current["order_no"] = number
                current["order_date"] = _day_text(now)
                current["order_qty"] = qty
                current["order_filled"] = 0
                current["cancel_no"] = ""
                print("ORDER 498400 BUY %s qty %s placed" % (price, qty))
    print("OK live" if live else "OK dry")
    return 0, current


def resolve_account(payload):
    """The one type-01 account containing 201-12. Empty when it is not unique."""
    if not _suffix_ok():
        return ""
    return gb._select_account(payload)


def _load_token_file(path):
    data = bot._load_json(path)
    if not isinstance(data, dict):
        return ""
    token = data.get("access_token")
    expires = data.get("expires_at")
    if not isinstance(token, str) or not token.strip():
        return ""
    if not isinstance(expires, (int, float)) or isinstance(expires, bool):
        return ""
    if expires <= time.time() + 60:
        return ""
    return token


def _load_token():
    """Reuse the shared NH token. Do not mint when it is still fresh."""
    return _load_token_file(bot._TOKEN_PATH)


def _issue_token(key, secret):
    """Mint only when the file has no other unexpired token."""
    current = gb._token if isinstance(gb._token, str) else ""
    fresh = _load_token()
    if fresh and fresh != current:
        return fresh
    return bot._quiet_issue(key, secret) or ""


def _quiet_emit(name, status, payload):
    return gb._rsp(payload)


def main():
    now = bot._now_kst()
    override = _override()
    if override == "bad":
        print("ERROR config")
        return 1
    if market_closed(now):
        if override is not None:
            state = load_state()
            apply_override(state, override)
            if not save_state(state):
                return 1
            print("rung %s" % (override,))
        print("skip: market holiday")
        return 0
    if not _suffix_ok():
        print("ERROR account not found")
        return 1
    key = os.environ.get("NHPLUG_APP_KEY", "")
    secret = os.environ.get("NHPLUG_APP_SECRET", "")
    if not isinstance(key, str) or not isinstance(secret, str) or not key.strip() or not secret.strip():
        print("ERROR config")
        return 1
    gb._key = key
    gb._secret = secret
    gb._secrets.extend((key, secret))
    gb._issue_token = _issue_token
    gb._emit = _quiet_emit
    token = _load_token() or _issue_token(key, secret)
    if not token:
        print(bot._last_http or "ERROR http token")
        return 1
    gb._token = token
    gb._secrets.append(token)

    status, _headers, payload = gb._post_bearer(gb.ACCTINFO_URL, gb._json_body({}), {})
    if status != 200 or not isinstance(payload, dict):
        _log_http("acctinfo", status, payload if isinstance(payload, dict) else {})
        return 1
    account = resolve_account(payload)
    if not account:
        print("ERROR account not found")
        return 1
    gb._remember_secret(account)

    state = load_state()
    today = _day_text(now)
    # An override changes which order we still have to cancel. Fetch with
    # the saved order date first, then let plan reset the rung.
    book = fetch_book(account, state, today)
    if book is None:
        return 1
    fill_rows, open_rows, balance_qty = book
    live = _live()

    def place(price, qty):
        if session_skip(now):
            return "closed", ""
        block = _post_object("buyableQuantity", BUYABLE_URL, buyable_body(account, price))
        if block is _KRX_CLOSED:
            return "closed", ""
        if block is None:
            return "reject", ""
        if not _enough_cash(block, qty):
            return "short", ""
        sent = _post_object("cashBuy", BUY_URL, buy_body(account, price, qty))
        if sent is _KRX_CLOSED:
            return "closed", ""
        number = _order_block_no(sent)
        if not number:
            return "reject", ""
        return "ok", number

    def cancel(order_no):
        if not _open_number(open_rows, order_no):
            return False
        sent = _post_object("cancel", CANCEL_URL, cancel_body(account, order_no))
        if sent is _KRX_CLOSED:
            return "closed"
        return _order_block_no(sent) != ""

    code, updated = run_once(
        state,
        fill_rows,
        open_rows,
        balance_qty,
        now,
        live,
        override if override is not None else None,
        place,
        cancel,
    )
    if not save_state(updated):
        return 1
    return code


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        print(bot._unexpected_type(exc))
        raise SystemExit(1)
