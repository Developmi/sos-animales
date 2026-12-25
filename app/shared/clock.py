"""Colombian time."""

from datetime import UTC, datetime, timedelta, timezone

# Colombia has no daylight saving time
BOGOTA = timezone(timedelta(hours=-5))


def campaign_now(now: datetime | None = None) -> datetime:
    """The instant in the form campaign times are stored.

    `starts_at` and `ends_at` hold what a Colombian clock showed, labelled UTC,
    so they are only comparable with this and never with the real UTC time.
    """
    return (now or datetime.now(UTC)).astimezone(BOGOTA).replace(tzinfo=UTC)


_MONTHS_ES = (
    "ENE",
    "FEB",
    "MAR",
    "ABR",
    "MAY",
    "JUN",
    "JUL",
    "AGO",
    "SEP",
    "OCT",
    "NOV",
    "DIC",
)


def month_abbr_es(value: datetime) -> str:
    """Three-letter Spanish month, independent of the server locale."""
    return _MONTHS_ES[value.month - 1]
