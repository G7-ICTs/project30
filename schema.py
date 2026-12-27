"""Event contract (section 4): one validator shared by every component."""
from datetime import datetime, timezone

TYPES = ("view", "click", "add_to_cart", "purchase", "search", "payment_failed")
PRODUCT_TYPES = ("view", "click", "add_to_cart", "purchase", "payment_failed")
MONEY_TYPES = ("add_to_cart", "purchase", "payment_failed")
DIMENSIONS = ("channel", "device", "region")   # optional; used to slice every metric


def parse_ts(ts):
    d = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="milliseconds")


def validate(e):
    """Return None if valid, else a short error string."""
    if not isinstance(e, dict):
        return "not an object"
    for f in ("event_id", "ts", "user_id", "session_id", "type"):
        if not e.get(f):
            return "missing " + f
    if e["type"] not in TYPES:
        return "bad type"
    try:
        parse_ts(e["ts"])
    except (ValueError, TypeError, AttributeError):
        return "bad timestamp"
    if e["type"] in PRODUCT_TYPES:
        for f in ("product_id", "category"):
            if not e.get(f):
                return "missing " + f
    for f in DIMENSIONS:
        if f in e and (not isinstance(e[f], str) or not e[f]):
            return "bad " + f
    if e["type"] in MONEY_TYPES:
        p, q = e.get("price"), e.get("qty")
        if isinstance(p, bool) or not isinstance(p, (int, float)) or p < 0:
            return "bad price"
        if isinstance(q, bool) or not isinstance(q, int) or q < 1:
            return "bad qty"
    return None
