"""Oil Club: compare the members-only weekly rate with the public quotes,
WITHOUT publishing the rate.

The repository, its history and its Actions logs are all public, so nothing
in this module may write or print the rate, or anything it could be worked
back from. It returns only a yes/no per quantity and the order deadline.

Environment: OILCLUB_USER, OILCLUB_PASS (repository secrets).
"""

from __future__ import annotations

import html as htmllib
import os
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests
from urllib.parse import urljoin, urlsplit

LONDON = ZoneInfo("Europe/London")
VAT = 1.05
LOGIN_URL = "https://members.oil-club.co.uk/lg"
CLUB_URL = "https://members.oil-club.co.uk/en/yourclub"


def order_window(now: datetime) -> datetime | None:
    """The weekly rate is posted on Friday afternoon and orders close at
    11:30 on Monday (London). Return that deadline if `now` is inside the
    Friday-to-Monday window, else None."""
    local = now.astimezone(LONDON)
    wd = local.weekday()  # Mon=0 .. Sun=6
    if wd == 4 and local.hour < 12:
        return None  # new rate is posted on Friday afternoon
    if wd in (4, 5, 6):
        monday = (local + timedelta(days=7 - wd)).date()
    elif wd == 0:
        monday = local.date()
    else:
        return None
    deadline = datetime(monday.year, monday.month, monday.day, 11, 30, tzinfo=LONDON)
    return deadline if local < deadline else None


def _agreed_rate_ppl(s: requests.Session, user: str, password: str) -> float | None:
    """Sign in and return this week's agreed club rate in pence per litre
    ex VAT, or None if no agreed rate is showing. Raises on sign-in failure.
    The return value must stay in memory only."""
    s.get("https://www.oil-club.co.uk/log-in/", timeout=30)
    trail = []

    def note(resp):
        for h in [*resp.history, resp]:
            u = urlsplit(h.url)
            trail.append(f"{h.status_code} {u.netloc}{u.path}")

    def follow_js(resp):
        # The site redirects with top.location.replace('...') / location.href = '...'
        for _ in range(3):
            m = re.search(r"location(?:\.href)?(?:\.replace\(|\s*=\s*)['\"]([^'\"]+)['\"]", resp.text[:2000])
            if not m or len(resp.text) > 5000:
                return resp
            resp = s.get(urljoin(resp.url, m.group(1)), timeout=30)
            note(resp)
        return resp

    r = s.post(
        LOGIN_URL,
        data={"usr": user, "pwd": password, "rememberMe": "on"},
        headers={"Referer": "https://www.oil-club.co.uk/log-in/", "Origin": "https://www.oil-club.co.uk"},
        timeout=30,
    )
    note(r)
    follow_js(r)
    r = s.get(CLUB_URL, timeout=30)
    note(r)
    r = follow_js(r)
    if "members.oil-club.co.uk" not in r.url or "logout" in r.url or "accessdenied" in r.url:
        # Addresses and cookie NAMES only: no page content, no values.
        print("Oil Club sign-in trail:", " -> ".join(trail), "| cookies:", sorted({c.name for c in s.cookies}))
        raise RuntimeError("sign-in failed")
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", r.text)
    text = re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", text)))
    m = re.search(r"agreed rate\W{0,10}£\s*([\d.]+)", text, re.I)
    if not m:
        # Yes/no facts only, safe for a public log.
        u = urlsplit(r.url)
        print(f"Oil Club page check: {u.netloc}{u.path} len={len(r.text)}"
              f" raw_agreed={'agreed' in r.text.lower()} text_agreed={'agreed rate' in text.lower()}"
              f" has_pound={'£' in text} has_history={'order history' in text.lower()}")
        return None
    rate = float(m.group(1))
    return rate * 100 if rate < 5 else rate  # £/L -> p/L


def check(public_rows: list[dict], now: datetime | None = None) -> dict:
    """Return the public flag for the page:
    {status, cheaper: {"500": bool, "1000": bool}, order_by}
    status: "cheaper" | "not_cheaper" | "closed" | "no_rate" | "unavailable" | "not_configured"
    """
    now = now or datetime.now(timezone.utc)
    user, password = os.environ.get("OILCLUB_USER"), os.environ.get("OILCLUB_PASS")
    if not (user and password):
        return {"status": "not_configured"}
    deadline = order_window(now)
    if not deadline:
        return {"status": "closed"}
    s = requests.Session()
    s.headers["User-Agent"] = (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    )
    try:
        ppl = _agreed_rate_ppl(s, user, password)
    except Exception as e:  # message must not include page content
        return {"status": "unavailable", "reason": type(e).__name__ + ": " + str(e)[:60]}
    if ppl is None:
        return {"status": "no_rate"}
    if not 60 <= ppl <= 200:
        return {"status": "unavailable", "reason": "rate failed sanity check"}
    eff = ppl * VAT  # all-in p/L; club orders have no service charge
    cheaper = {}
    for size in (500, 1000):
        best = min((r["eff_ppl"] for r in public_rows if r["litres"] == size), default=None)
        cheaper[str(size)] = best is not None and eff < best
    return {
        "status": "cheaper" if any(cheaper.values()) else "not_cheaper",
        "cheaper": cheaper,
        "order_by": deadline.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:00Z"),
    }
