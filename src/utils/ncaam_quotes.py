"""Executable NCAAM prices used by the live model and historical replay."""
from datetime import datetime, timedelta, timezone

PLAYABLE_BOOKS = ("DraftKings", "FanDuel")
_PLAYABLE_NAMES = frozenset(book.lower() for book in PLAYABLE_BOOKS)


def is_playable_retail_book(name):
    return str(name or "").strip().lower() in _PLAYABLE_NAMES


def recent_retail_quote(quote, as_of):
    if not is_playable_retail_book(quote.get('book')):
        return False
    try:
        stamp = quote['captured_at']
        if not isinstance(stamp, datetime):
            stamp = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return timedelta(0) <= as_of - stamp <= timedelta(minutes=90)
    except (KeyError, AttributeError, TypeError, ValueError):
        return False


def executable_moneyline_quote(quote, as_of):
    if not recent_retail_quote(quote, as_of):
        return False
    try:
        price = float(quote["price"])
        return price.is_integer() and abs(price) >= 100
    except (KeyError, ValueError, TypeError, OverflowError):
        return False
