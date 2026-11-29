"""Lecture des plannings Scheduler (sans dépendance à Home Assistant).

On ne modifie rien : on cherche seulement, pour chaque thermostat, le prochain
créneau qui le passe en confort.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
ALIASES = {
    "daily": DAYS,
    "workday": DAYS[:5],
    "weekend": DAYS[5:],
}


def _weekdays(raw: list[str] | None) -> set[str]:
    days: set[str] = set()
    for d in raw or []:
        days.update(ALIASES.get(d, [d]))
    return days


def _slot_start(slot: str) -> tuple[int, int] | None:
    """'05:15 - 06:30' -> (5, 15)."""
    try:
        start = slot.split("-")[0].strip()
        h, m = start.split(":")[:2]
        return int(h), int(m)
    except (ValueError, AttributeError):
        return None


def _is_comfort(action: dict[str, Any] | None) -> bool:
    if not action:
        return False
    data = action.get("data") or action.get("service_data") or {}
    return (
        str(action.get("service", "")).endswith("set_preset_mode")
        and data.get("preset_mode") == "comfort"
    )


def next_comfort(
    schedules: list[dict[str, Any]], climate_id: str, now: datetime, days_ahead: int = 8
) -> datetime | None:
    """Prochain début de créneau « confort » pour ce thermostat (heure locale)."""
    best: datetime | None = None
    for sch in schedules:
        if climate_id not in (sch.get("entities") or []):
            continue
        days = _weekdays(sch.get("weekdays"))
        slots = sch.get("timeslots") or []
        actions = sch.get("actions") or []
        for i, slot in enumerate(slots):
            if i >= len(actions) or not _is_comfort(actions[i]):
                continue
            hm = _slot_start(slot)
            if hm is None:
                continue
            for offset in range(days_ahead):
                day = (now + timedelta(days=offset)).date()
                if DAYS[day.weekday()] not in days:
                    continue
                start = now.replace(
                    year=day.year, month=day.month, day=day.day,
                    hour=hm[0], minute=hm[1], second=0, microsecond=0,
                )
                if start > now:
                    if best is None or start < best:
                        best = start
                    break
    return best
