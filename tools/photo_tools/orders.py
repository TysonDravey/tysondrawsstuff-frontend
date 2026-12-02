"""Website orders, read straight from Stripe (the record of every sale), for the TDS Admin Orders tab.

Shipping is tracked on the Stripe payment itself, as metadata on its PaymentIntent:
  tds_shipped   date it went out (YYYY-MM-DD); empty = not shipped yet
  tds_tracking  Canada Post tracking number, if any
so there's nothing else to keep in step, and every past order is already here.

Key: STRIPE_ADMIN_KEY in frontend/.env.railway — a restricted live key with
  Checkout Sessions: Read, PaymentIntents: Write, Charges: Write, Refunds: Write
  (Stripe files refunds under Charges, so refunding needs Charges: Write).
Without it, the test key STRIPE_SECRET_KEY from .env.local is used (test orders only).
"""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

import requests

FRONTEND = Path(__file__).resolve().parents[2]
API = "https://api.stripe.com/v1"


def _env(path: Path) -> dict:
    vals = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            m = re.match(r"\s*([A-Z0-9_]+)\s*=\s*(.*)\s*$", line)
            if m:
                vals[m.group(1)] = m.group(2).strip().strip('"').strip("'")
    return vals


def key() -> str:
    k = _env(FRONTEND / ".env.railway").get("STRIPE_ADMIN_KEY") or _env(FRONTEND / ".env.local").get("STRIPE_SECRET_KEY")
    if not k:
        raise RuntimeError("No Stripe key: add STRIPE_ADMIN_KEY=rk_live_… to frontend/.env.railway.")
    return k


def test_mode() -> bool:
    return "_test_" in key()


def _get(path: str, params) -> dict:
    r = requests.get(API + path, params=params, auth=(key(), ""), timeout=60)
    if not r.ok:
        raise RuntimeError(f"Stripe said no ({r.status_code}): {r.json().get('error', {}).get('message', r.text[:200])}")
    return r.json()


def orders(limit: int = 300) -> list[dict]:
    """Paid website orders (not market sales), newest first, flattened for the Orders tab."""
    out, after = [], None
    while len(out) < limit:
        params = [("limit", 100), ("status", "complete"), ("expand[]", "data.payment_intent.latest_charge")]
        if after:
            params.append(("starting_after", after))
        page = _get("/checkout/sessions", params)
        for s in page["data"]:
            md = s.get("metadata") or {}
            if s.get("payment_status") != "paid" or md.get("sale_type") == "market":
                continue
            out.append(_flatten(s))
        if not page.get("has_more") or not page["data"]:
            break
        after = page["data"][-1]["id"]
    return out


def _flatten(s: dict) -> dict:
    md = s.get("metadata") or {}
    pi = s.get("payment_intent") if isinstance(s.get("payment_intent"), dict) else {}
    pmd = pi.get("metadata") or {}
    charge = pi.get("latest_charge") if isinstance(pi.get("latest_charge"), dict) else {}
    cd = s.get("customer_details") or {}
    ship = ((s.get("collected_information") or {}).get("shipping_details") or s.get("shipping_details")
            or {"name": cd.get("name"), "address": cd.get("address")})
    variant = md.get("variant") or ""   # older checkouts (before 2026) didn't record poster/original
    return {
        "id": s["id"],
        "pi": pi.get("id") or s.get("payment_intent"),
        "date": dt.datetime.fromtimestamp(s["created"]),
        "title": (md.get("productTitle") or "?").replace(" - Original Art", ""),
        "slug": md.get("productSlug") or "",
        "variant": {"poster": "Poster", "small-print": "8×10 print", "original": "Original"}.get(variant, variant or "Item"),
        "total": (s.get("amount_total") or 0) / 100,
        "currency": (s.get("currency") or "cad").upper(),
        "email": cd.get("email") or "",
        "phone": cd.get("phone") or "",
        "name": ship.get("name") or cd.get("name") or "",
        "address": ship.get("address") or {},
        "shipped": pmd.get("tds_shipped", ""),
        "tracking": pmd.get("tds_tracking", ""),
        "refunded": bool(charge.get("refunded")) or (charge.get("amount_refunded") or 0) > 0,
        "refunded_amount": (charge.get("amount_refunded") or 0) / 100,
        "original": variant == "original" and bool(pmd.get("tds_original")),   # still counts as sold on the site
        "live": bool(s.get("livemode")),
    }


def address_text(o: dict) -> str:
    """The shipping label, one line per row."""
    a = o["address"] or {}
    city = " ".join(x for x in (a.get("city"), a.get("state"), a.get("postal_code")) if x)
    lines = [o["name"], a.get("line1"), a.get("line2"), city, a.get("country") if a.get("country") != "CA" else ""]
    return "\n".join(x for x in lines if x)


def mark_shipped(o: dict, tracking: str, shipped: bool = True) -> None:
    """Save (or clear) the shipped date and tracking number on the order's Stripe payment."""
    if not o.get("pi"):
        raise RuntimeError("This order has no Stripe payment to save to.")
    date = dt.date.today().isoformat() if shipped else ""
    r = requests.post(f"{API}/payment_intents/{o['pi']}", auth=(key(), ""), timeout=60,
                      data={"metadata[tds_shipped]": date, "metadata[tds_tracking]": tracking.strip() if shipped else ""})
    if not r.ok:
        raise RuntimeError(f"Stripe said no ({r.status_code}): {r.json().get('error', {}).get('message', r.text[:200])}")
    o["shipped"], o["tracking"] = date, (tracking.strip() if shipped else "")


def can_refund(pi: str | None) -> bool | None:
    """Whether this key may refund, asked by refunding $0 of a real payment: Stripe refuses that either way
    (nothing is refunded), with 403 if the key lacks the permission. Stripe only checks permissions after
    finding the payment, so a made-up id can't be used. None = no payment to check against yet."""
    if not pi:
        return None
    r = requests.post(f"{API}/refunds", data={"payment_intent": pi, "amount": 0}, auth=(key(), ""), timeout=30)
    return r.status_code not in (401, 403)


def refund(o: dict, amount: float | None = None, release_original: bool = False) -> None:
    """Refund the order (all of it, or `amount` dollars). With release_original, the original also stops
    counting as sold on the website (its payment loses the tds_original tag the checkout checks)."""
    if not o.get("pi"):
        raise RuntimeError("This order has no Stripe payment to refund.")
    data = {"payment_intent": o["pi"], "reason": "requested_by_customer"}
    if amount is not None:
        data["amount"] = round(amount * 100)
    r = requests.post(f"{API}/refunds", auth=(key(), ""), timeout=60, data=data)
    if not r.ok:
        msg = r.json().get("error", {}).get("message", r.text[:200])
        if r.status_code in (401, 403):
            msg = ("The Stripe key isn't allowed to refund yet. In Stripe → Developers → API keys, edit the "
                   "TDS Admin key and set Charges: Write and Refunds: Write.")
        raise RuntimeError(f"Stripe said no ({r.status_code}): {msg}")
    o["refunded"] = True
    o["refunded_amount"] = o.get("refunded_amount", 0) + (amount if amount is not None else o["total"])
    if release_original and o.get("original"):
        u = requests.post(f"{API}/payment_intents/{o['pi']}", auth=(key(), ""), timeout=60,
                          data={"metadata[tds_original]": ""})
        if not u.ok:
            raise RuntimeError(f"Refunded, but couldn't put the original back up for sale ({u.status_code}): "
                               f"{u.json().get('error', {}).get('message', u.text[:200])}")
        o["original"] = False


def dashboard_url(o: dict) -> str:
    return f"https://dashboard.stripe.com/{'' if o['live'] else 'test/'}payments/{o['pi']}"


def tracking_url(number: str) -> str:
    return f"https://www.canadapost-postescanada.ca/track-reperez/en#/search?searchFor={number.strip()}"
