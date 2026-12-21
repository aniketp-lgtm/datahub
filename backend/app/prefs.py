"""Each person's saved choices (theme, time zone, formats, notifications), kept in users.prefs."""
from zoneinfo import available_timezones

from .models import User

DEFAULTS = {"theme": "system", "timezone": "", "date_format": "dmy", "time_format": "24h",
            "notify_access": True, "notify_files": True}
# What each in-site notification kind belongs to. "security" is always delivered.
CATEGORIES = {"access": "access", "request": "access", "security": "security", "privacy": "security"}


def category_of(kind: str) -> str:
    return CATEGORIES.get(kind, "files")


def timezones() -> set[str]:
    return available_timezones()


def display(u: User) -> dict:
    """Saved choices with the defaults filled in."""
    return {**DEFAULTS, **(u.prefs or {})}
