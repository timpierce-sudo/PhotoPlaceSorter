"""Holidays and personal occasions (birthdays, anniversaries, a wedding day).

Public holidays come from the ``holidays`` package (MIT licence, pure Python),
which knows the rules for each country, including dates that move every year
such as Easter or Thanksgiving. Without it, sorting by occasion still works
with the occasions you add yourself.

Your occasions and chosen country are kept in a small JSON file in your user
settings folder, so they're remembered between runs (see :func:`settings_path`).
"""
from __future__ import annotations

import calendar
import json
import locale
import os
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional, Tuple

try:
    import holidays as _holidays
    HOLIDAYS_SUPPORTED = True
except ImportError:  # pragma: no cover - depends on install
    _holidays = None
    HOLIDAYS_SUPPORTED = False

DEFAULT_COUNTRY = "US"
# Besides official days off, include well-loved days where a country lists
# them (in the US: Valentine's Day, Easter, Mother's Day, Halloween ...).
_CATEGORIES = ("public", "unofficial")

MONTHS = list(calendar.month_name)[1:]  # "January" ... "December"


@dataclass
class Occasion:
    """A day you care about. With no ``year`` it repeats every year (a birthday);
    with one, it happened once (a wedding)."""

    name: str
    month: int
    day: int
    year: Optional[int] = None

    @property
    def repeats(self) -> bool:
        return self.year is None

    def falls_on(self, d: date) -> bool:
        """True if this occasion is on day ``d``.

        A February 29 birthday is celebrated on February 28 in other years.
        """
        if self.year is not None and self.year != d.year:
            return False
        if (self.month, self.day) == (d.month, d.day):
            return True
        return (self.month, self.day) == (2, 29) and (d.month, d.day) == (2, 28) \
            and not calendar.isleap(d.year)

    def describe(self) -> str:
        """'June 14, every year' or 'May 3, 2025'."""
        when = f"{MONTHS[self.month - 1]} {self.day}"
        return f"{when}, every year" if self.repeats else f"{when}, {self.year}"

    def to_dict(self) -> dict:
        return {"name": self.name, "month": self.month, "day": self.day, "year": self.year}

    @classmethod
    def from_dict(cls, data: dict) -> "Occasion":
        year = data.get("year")
        return cls(str(data["name"]).strip(), int(data["month"]), int(data["day"]),
                   int(year) if year not in (None, "") else None)

    def validate(self) -> Optional[str]:
        """A message saying what's wrong, or None when the occasion is fine."""
        if not self.name.strip():
            return "Give the occasion a name."
        if not 1 <= self.month <= 12:
            return "Choose a month."
        leap_year = 2000  # lets a repeating occasion be on February 29
        try:
            date(self.year if self.year is not None else leap_year, self.month, self.day)
        except ValueError:
            return f"{MONTHS[self.month - 1]} doesn't have a day {self.day}" + (
                f" in {self.year}." if self.year is not None else ".")
        return None


# ---------------------------------------------------------------- public holidays

class HolidayCalendar:
    """Public holidays for one country, looked up by day. Years are loaded as needed."""

    def __init__(self, country: str = DEFAULT_COUNTRY) -> None:
        self.country = country
        self._table = None
        if HOLIDAYS_SUPPORTED and country:
            try:
                plain = _holidays.country_holidays(country)
            except NotImplementedError:  # unknown country code: no public holidays
                return
            wanted = tuple(c for c in _CATEGORIES if c in plain.supported_categories) or ("public",)
            self._table = _holidays.country_holidays(country, categories=wanted)

    def name_on(self, d: date) -> Optional[str]:
        """The holiday's name on day ``d``, or None. When two fall on one day, the first."""
        if self._table is None or d not in self._table:  # "in" also loads that year
            return None
        return self._table.get(d, "").split("; ")[0] or None


def country_choices() -> List[Tuple[str, str]]:
    """Every country the holidays package knows, as (code, name), sorted by name."""
    if not HOLIDAYS_SUPPORTED:
        return []
    try:
        from holidays.registry import COUNTRIES
    except ImportError:  # pragma: no cover - older holidays versions
        return sorted(((c, c) for c in _holidays.list_supported_countries() if len(c) == 2),
                      key=lambda item: item[1])
    found: Dict[str, str] = {}
    for module, info in COUNTRIES.items():
        code = info[1]
        found[code] = _country_name(module)
    return sorted(found.items(), key=lambda item: item[1])


def _country_name(module: str) -> str:
    """'united_states' -> 'United States', 'bosnia_and_herzegovina' -> 'Bosnia and Herzegovina'."""
    small = {"and", "of", "the", "da", "du", "de"}
    words = module.split("_")
    return " ".join(w if (i and w in small) else w.capitalize() for i, w in enumerate(words))


def guess_country() -> str:
    """The country from the computer's language setting ('en_GB' -> 'GB'), else the US."""
    try:
        lang = locale.getlocale()[0] or os.environ.get("LANG", "")
    except ValueError:
        lang = os.environ.get("LANG", "")
    code = lang.split(".")[0].split("_")[-1].upper() if "_" in (lang or "") else ""
    known = {c for c, _ in country_choices()}
    return code if code in known else DEFAULT_COUNTRY


# ---------------------------------------------------------------- remembered settings

def settings_path() -> Path:
    """Where the app keeps your occasions and country.

    macOS: ~/Library/Application Support/Photo Place Sorter/settings.json
    Windows: %APPDATA%\\Photo Place Sorter\\settings.json
    Linux: ~/.config/photo-place-sorter/settings.json
    """
    override = os.environ.get("PHOTO_PLACE_SORTER_SETTINGS")  # tests and portable installs
    if override:
        return Path(override)
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "Photo Place Sorter" / "settings.json"
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
        return base / "Photo Place Sorter" / "settings.json"
    base = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    return base / "photo-place-sorter" / "settings.json"


def load_settings(path: Optional[Path] = None) -> dict:
    """The saved settings, or {} when there are none or the file is damaged."""
    path = Path(path) if path else settings_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_settings(updates: dict, path: Optional[Path] = None) -> None:
    """Merge ``updates`` into the saved settings and write them back."""
    path = Path(path) if path else settings_path()
    data = load_settings(path)
    data.update(updates)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)  # never leaves a half-written file behind


def load_occasions(path: Optional[Path] = None) -> List[Occasion]:
    """Your saved occasions; entries that can't be read are skipped."""
    found = []
    for item in load_settings(path).get("occasions", []):
        try:
            occasion = Occasion.from_dict(item)
        except (KeyError, TypeError, ValueError):
            continue
        if occasion.validate() is None:
            found.append(occasion)
    return found


def save_occasions(occasions: List[Occasion], path: Optional[Path] = None) -> None:
    save_settings({"occasions": [o.to_dict() for o in occasions]}, path)


def load_occasions_file(path: Path) -> List[Occasion]:
    """Occasions from a JSON file you made: a list, or {"occasions": [...]} as the app saves.

    Raises ValueError with a readable message when the file can't be used.
    """
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"can't read {path}: {exc.strerror or exc}") from None
    except ValueError as exc:
        raise ValueError(f"{path} isn't valid JSON: {exc}") from None
    items = data.get("occasions", []) if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ValueError(f"{path} should hold a list of occasions")
    found = []
    for n, item in enumerate(items, 1):
        try:
            occasion = Occasion.from_dict(item)
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"occasion {n} in {path} needs a name, month and day") from None
        problem = occasion.validate()
        if problem:
            raise ValueError(f"occasion {n} in {path}: {problem}")
        found.append(occasion)
    return found
