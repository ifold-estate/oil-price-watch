"""Kerosene price check for Ifold Estate (RH14 0UG).

Collects all-in quotes for 500 L and 1000 L of standard heating kerosene
from suppliers that publish prices without a login, and appends them to
data/history.json. Runs unattended on GitHub Actions.

Environment:
  QUOTE_EMAIL  address entered in quote forms that require one
               (Northover, BoilerJuice). Those suppliers are skipped if unset.
"""

from __future__ import annotations

import html as htmllib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

POSTCODE = "RH14 0UG"
DISTRICT = "RH14"
SIZES = (500, 1000)
VAT = 1.05
ROOT = Path(__file__).resolve().parent.parent
HISTORY = ROOT / "data" / "history.json"
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


def session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "en-GB,en;q=0.9"})
    return s


def page_text(markup: str) -> str:
    """Rough innerText: drop scripts/styles, turn block tags into newlines."""
    t = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", markup)
    t = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h\d|section|article|label|span|td|th|button|a)>", "\n", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = htmllib.unescape(t)
    t = re.sub(r"[ \t\r\f\v]+", " ", t)
    t = re.sub(r"\s*\n\s*", "\n", t)
    return t.strip()


def flat(markup: str) -> str:
    return re.sub(r"\s+", " ", page_text(markup))


def money(s: str) -> float:
    return float(s.replace(",", ""))


def row(supplier, tanker, litres, ppl, total, delivery, note=""):
    return {
        "supplier": supplier,
        "tanker": tanker,
        "litres": litres,
        "ppl_ex_vat": round(ppl, 2),
        "total_gbp": round(total, 2),
        "eff_ppl": round(total / litres * 100, 2),
        "delivery": delivery,
        "kind": "quote",
        "note": note,
    }


# ---------------------------------------------------------------- suppliers


def homefuels(s: requests.Session, email: str | None):
    out = []
    for q in SIZES:
        r = s.get(
            "https://homefuelsdirect.co.uk/index.php",
            params={
                "option": "com_virtuemart", "view": "cart", "task": "locateJS",
                "format": "json", "ftype": "1", "customer_uniqid": "",
                "customer_county": "", "pcode": POSTCODE, "qty": q, "async": "true",
            },
            timeout=30,
        )
        r.raise_for_status()
        prices = r.json()["prices"]
        opts = [
            (v["ppl_total_net"] * 100, float(v["orderTotal"]))
            for v in prices.values()
            if v and float(v.get("orderTotal") or 0) > 0
        ]
        ppl, total = min(opts, key=lambda o: o[1])
        out.append(row("HomeFuels Direct", "Standard", q, ppl, total, "Date shown on their site"))
    return out


def bell(s: requests.Session, email: str | None):
    out = []
    pat = re.compile(
        r"delivery within (\d+) working days\s*([\d.]+) pence/litre \(exc\. VAT\)\s*£\s*([\d.,]+) inc\. VAT",
        re.I,
    )
    for q in SIZES:
        r = s.get(
            "https://www.bellfuels.co.uk/pre_quote",
            params={"postcode": DISTRICT, "litres": q, "urgency": 10},
            timeout=30,
        )
        r.raise_for_status()
        opts = [(int(d), float(p), money(t)) for d, p, t in pat.findall(flat(r.text))]
        if not opts:
            raise ValueError(f"no price found for {q} L")
        days, ppl, total = min(opts, key=lambda o: o[2])
        out.append(row("Bell Fuels", "Standard", q, ppl, total, f"Within {days} working days"))
    return out


NORTHOVER_VEHICLES = {1: "Standard", 2: "4-wheeler"}


def northover(s: requests.Session, email: str | None):
    if not email:
        raise RuntimeError("QUOTE_EMAIL not set")
    out = []
    pat = re.compile(
        r"(\d{1,2} [A-Z]{3}) (.{0,60}?)([\d.]+)p per litre \(exc VAT\) £([\d,.]+) inc VAT"
    )
    for v, tanker in NORTHOVER_VEHICLES.items():
        for q in SIZES:
            opts = []
            for attempt in range(3):
                if attempt:
                    time.sleep(4 * attempt)
                r = s.get(
                    "https://www.northover-energy.co.uk/Quote",
                    params={
                        "productid": 1, "qty": q, "vehicle": v, "location": POSTCODE,
                        "heardfrom": 8, "email": email, "usage": "domestic",
                        "getQuote": "Get a Quote",
                    },
                    timeout=40,
                )
                if "quote limit" in r.text.lower():
                    raise RuntimeError("daily online quote limit reached")
                opts = [(d, float(p), money(t)) for d, _, p, t in pat.findall(flat(r.text))]
                if opts:
                    break
            if not opts:
                snippet = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "<email>", flat(r.text))[:600]
                print(f"Northover debug: HTTP {r.status_code} url={re.sub(r'email=[^&]+', 'email=<email>', r.url)}\n{snippet}", file=sys.stderr)
                MISSING.append(f"Northover {tanker} {q} L")
                continue
            date, ppl, total = min(opts, key=lambda o: o[2])
            out.append(row("Northover Energy", tanker, q, ppl, total, f"By {date.title()}"))
    if not out:
        raise ValueError("no prices returned")
    return out


BJ_TANKERS = {
    "Standard Tanker": "Standard",
    "4 Wheeler": "4-wheeler",
    "Baby Tanker": "Baby tanker",
    "Micro Tanker": "Micro tanker",
}


def boilerjuice(s: requests.Session, email: str | None):
    if not email:
        raise RuntimeError("QUOTE_EMAIL not set")
    out = []
    pat = re.compile(r"Delivery on or before\s+(.+?)\s+([\d.]+)\s*ppl(?:\s*\(ex\.? VAT\))?\s+£\s*([\d,.]+)", re.S)
    fee_pat = re.compile(r"£\s*([\d.]+) service charge", re.I)
    for form_tanker, tanker in BJ_TANKERS.items():
        for q in SIZES:
            home = s.get("https://www.boilerjuice.com/uk", timeout=30)
            home.raise_for_status()
            token = re.search(
                r'id="buyNowQuoteForm".*?name="authenticity_token" value="([^"]+)"', home.text, re.S
            )
            if not token:
                raise ValueError("quote form not found")
            data = {
                "authenticity_token": htmllib.unescape(token.group(1)),
                "usage": "domestic",
                "oil_type": "Heating Oil (Kerosene28)",
                "theTanker": form_tanker,
                "volume": str(q),
                "postcode": POSTCODE,
                "email": email,
                "opt_out_email": "1",
                "skip_opt_out_email": "0",
            }
            r = s.post("https://www.boilerjuice.com/uk/journeys/core/quote", data=data, timeout=40)
            text = page_text(r.text)
            if DEBUG_DIR:
                (DEBUG_DIR / f"bj-{tanker}-{q}.html").write_text(f"<!-- {r.url} -->\n" + r.text)
            opts = [(d.strip(), float(p), money(t)) for d, p, t in pat.findall(text)]
            if not opts:
                # Micro tanker is not offered everywhere; skip quietly.
                if form_tanker == "Micro Tanker":
                    break
                snippet = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "<email>", text)[:1500]
                title = re.search(r"(?is)<title>(.*?)</title>", r.text)
                print(f"BoilerJuice debug: url={r.url} title={title and title.group(1).strip()!r}\n{snippet}", file=sys.stderr)
                raise ValueError(f"no price for {tanker} {q} L (HTTP {r.status_code})")
            date, ppl, total = min(opts, key=lambda o: o[2])
            fee = fee_pat.search(text)
            note = f"Includes £{fee.group(1)} service charge" if fee else "Includes service charge"
            out.append(row("BoilerJuice", tanker, q, ppl, total, f"By {date}", note))
    return out


def tanktopper(s: requests.Session, email: str | None):
    """Gravity Forms quote (form 1, no captcha). Standard tanker only online;
    their 4x4 Land Rover option is by phone."""
    if not email:
        raise RuntimeError("QUOTE_EMAIL not set")
    out = []
    pat = re.compile(
        r"(\d+) working days on or before (\w+ \d{1,2}(?:st|nd|rd|th)? \w+)\s+([\d.]+) ppl.*?£([\d,.]+)\s*\*?\s*\(inc VAT\)",
        re.S,
    )
    for q in SIZES:
        home = s.get("https://online.tanktopper.co.uk/", timeout=30)
        home.raise_for_status()
        state = re.search(r"name='state_1' value='([^']*)'", home.text)
        if not state:
            raise ValueError("quote form not found")
        data = {
            "input_3": DISTRICT, "input_6": POSTCODE, "input_4": str(q), "input_2": email,
            "input_5": "", "is_submit_1": "1", "gform_submit": "1", "gform_unique_id": "",
            "state_1": state.group(1), "gform_target_page_number_1": "0",
            "gform_source_page_number_1": "1", "gform_field_values": "",
        }
        r = s.post("https://online.tanktopper.co.uk/", data=data, timeout=40)
        text = flat(r.text)
        opts = [(int(d), dt, float(p), money(t)) for d, dt, p, t in pat.findall(text)]
        if not opts:
            raise ValueError(f"no price for {q} L (HTTP {r.status_code})")
        days, date, ppl, total = min(opts, key=lambda o: o[3])
        wd, dd, mon = re.sub(r"(\d)(st|nd|rd|th)", r"\1", date).split()
        date = f"{wd[:3]} {dd} {mon[:3]}"
        fee = re.search(r"£\s*([\d.]+) Service Charge", text, re.I)
        note = f"Includes £{fee.group(1)} service charge" if fee else ""
        if "4x4" in text:
            note = (note + "; " if note else "") + "4x4 Land Rover for narrow roads: phone 0800 038 4437"
        out.append(row("TankTopper", "Standard", q, ppl, total, f"By {date}", note))
    return out


MISSING: list[str] = []  # individual quotes that failed while the supplier partly worked

SUPPLIERS = {
    "HomeFuels Direct": homefuels,
    "Bell Fuels": bell,
    "Northover Energy": northover,
    "BoilerJuice": boilerjuice,
    "TankTopper": tanktopper,
}


# ---------------------------------------------------------------- main


def sane(r) -> bool:
    return 70 <= r["eff_ppl"] <= 180


# Suppliers with a daily quote limit: skipped once they have prices for the
# current UTC day. A failed check doesn't count, so the next run tries again.
ONCE_A_DAY = {"Northover Energy"}


def have_today(history: dict, supplier: str, run_at: str) -> bool:
    return any(
        r["supplier"] == supplier and r["run_at"][:10] == run_at[:10]
        for r in history["rows"]
    )


DEBUG_DIR: Path | None = None


def main() -> int:
    import argparse
    global DEBUG_DIR
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="check just this supplier")
    ap.add_argument("--dry-run", action="store_true", help="print rows, don't save")
    ap.add_argument("--debug", type=Path, help="save raw responses to this folder")
    args = ap.parse_args()
    if args.debug:
        args.debug.mkdir(parents=True, exist_ok=True)
        DEBUG_DIR = args.debug
    email = os.environ.get("QUOTE_EMAIL") or None
    run_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ").replace("Z", ":00Z")
    s = session()
    history = json.loads(HISTORY.read_text()) if HISTORY.exists() else {"rows": [], "runs": []}
    rows, failures = [], {}
    for name, fn in SUPPLIERS.items():
        if args.only and args.only.lower() not in name.lower():
            continue
        if name in ONCE_A_DAY and not args.only and have_today(history, name, run_at):
            print(f"skip {name}: already checked today", file=sys.stderr)
            continue
        try:
            got = fn(s, email)
            bad = [r for r in got if not sane(r)]
            if bad:
                failures[name] = f"implausible price dropped: {bad[0]['eff_ppl']}p/L"
            got = [r for r in got if sane(r)]
            rows += got
            print(f"ok   {name}: {len(got)} rows", file=sys.stderr)
            miss = [m for m in MISSING if m.split()[0] in name]
            if miss:
                failures[name] = "missing " + ", ".join(miss)
        except Exception as e:  # keep going with the other suppliers
            failures[name] = str(e)[:200]
            print(f"FAIL {name}: {e}", file=sys.stderr)

    club = None
    if not args.only or "club" in args.only.lower():
        import oilclub
        club = oilclub.check(rows)
        club["checked"] = run_at
        # Only the flag is printed or saved: never the club's rate.
        print(f"Oil Club: {club['status']}", file=sys.stderr)

    if args.dry_run:
        print(json.dumps(rows, indent=1, ensure_ascii=False))
        print(f"oil club flag: {club}")
        print(f"failures: {failures or 'none'}")
        return 0

    for r in rows:
        r["run_at"] = run_at
    history["rows"] += rows
    history["runs"].append({"run_at": run_at, "rows": len(rows), "failures": failures})
    history["updated"] = run_at
    if club is not None:
        history["oil_club"] = club
    HISTORY.write_text(json.dumps(history, ensure_ascii=False, separators=(",", ":")))

    print(f"{len(rows)} rows saved for {run_at}; failures: {failures or 'none'}")
    return 0 if rows else 1


if __name__ == "__main__":
    sys.exit(main())
