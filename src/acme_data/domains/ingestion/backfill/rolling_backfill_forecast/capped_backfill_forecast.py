"""Capped backfill forecasts: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.forecast.rolling_throttle_draft import RollingThrottleDraft
from acme_data.domains.ingestion.throttle.forecast.rolling_throttle_preference import (
    normalize_rolling_throttle_preference_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CappedBackfillForecastStatus(StrEnum):
    """Where a capped backfill forecast is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedBackfillForecast:
    """One capped backfill forecast, with what the planners need to act on it."""

    code: str
    title: str
    sequence: int
    grace_days: int
    starts_at: int
    limit: int
    attributes: dict[str, str]
    attempts: int
    locale: str
    approved: bool
    status: CappedBackfillForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedBackfillForecastStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedBackfillForecastStatus) -> bool:
        match self.status:
            case CappedBackfillForecastStatus.IDLE:
                match next_:
                    case CappedBackfillForecastStatus.WARMING | CappedBackfillForecastStatus.DRAINING:
                        return True
                return False
            case CappedBackfillForecastStatus.WARMING:
                return next_ == CappedBackfillForecastStatus.STOPPED
            case CappedBackfillForecastStatus.READY:
                match next_:
                    case CappedBackfillForecastStatus.DRAINING | CappedBackfillForecastStatus.STOPPED:
                        return True
                return False
            case CappedBackfillForecastStatus.DRAINING:
                match next_:
                    case CappedBackfillForecastStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedBackfillForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped backfill forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(float(self.starts_at) * float(self.attempts), 2)

    def copy(self) -> CappedBackfillForecast:
        return CappedBackfillForecast(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            grace_days=self.grace_days,
            starts_at=self.starts_at,
            limit=self.limit,
            attributes=self.attributes,
            attempts=self.attempts,
            locale=self.locale,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_capped_backfill_forecast(code: str, title: str) -> CappedBackfillForecast:
    """Starts a capped backfill forecast in status idle."""
    return CappedBackfillForecast(
        code=code,
        title=title,
        sequence=0,
        grace_days=0,
        starts_at=0,
        limit=0,
        attributes={},
        attempts=0,
        locale="",
        approved=False,
        status=CappedBackfillForecastStatus.IDLE,
    )


class CappedBackfillForecastRule(Protocol):
    """A rule a capped backfill forecast must pass. Check returns its problems, or none."""

    def check(self, item: CappedBackfillForecast) -> list[str]: ...


@dataclass
class CappedBackfillForecastStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedBackfillForecast) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class CappedBackfillForecastAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: CappedBackfillForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is above maximum"]
        return []


@dataclass
class CappedBackfillForecastRequiredCodeRule:
    message: str

    def check(self, item: CappedBackfillForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedBackfillForecastApprovedGuardRule:
    limit: int

    def check(self, item: CappedBackfillForecast) -> list[str]:
        if item.approved and item.sequence > self.limit:
            return [f"sequence {item.sequence} exceeds {self.limit} while approved"]
        return []


@dataclass
class CappedBackfillForecastTitleLengthRule:
    max_length: int

    def check(self, item: CappedBackfillForecast) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedBackfillForecastValidator:
    """Runs every rule of a capped backfill forecast."""

    rules: list[CappedBackfillForecastRule]

    def validate(self, item: CappedBackfillForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedBackfillForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedBackfillForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_backfill_forecast_validator() -> CappedBackfillForecastValidator:
    return CappedBackfillForecastValidator(
        rules=[CappedBackfillForecastStartsAtRangeRule(min=1000, max=86400), CappedBackfillForecastAllowedLocaleRule(allowed=[]), CappedBackfillForecastRequiredCodeRule(message="capped backfill forecast needs this field"), CappedBackfillForecastApprovedGuardRule(limit=86400), CappedBackfillForecastTitleLengthRule(max_length=255)],
    )


class CappedBackfillForecastStore(Protocol):
    """Keeps capped backfill forecasts by code."""

    def find(self, code: str) -> CappedBackfillForecast | None: ...

    def save(self, item: CappedBackfillForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedBackfillForecast]: ...


@dataclass
class MemoryCappedBackfillForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedBackfillForecast]
    order: list[str]

    def find(self, code: str) -> CappedBackfillForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedBackfillForecast) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[CappedBackfillForecast]:
        out: list[CappedBackfillForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_backfill_forecast_store() -> CappedBackfillForecastStore:
    return MemoryCappedBackfillForecastStore(items={}, order=[])


@dataclass
class CachedCappedBackfillForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedBackfillForecastStore
    entries: dict[str, CappedBackfillForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedBackfillForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedBackfillForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedBackfillForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedBackfillForecast]:
        return self.inner.list()


def new_cached_capped_backfill_forecast_store(
    inner: MemoryCappedBackfillForecastStore,
    ttl: int,
    clock: Clock,
) -> CappedBackfillForecastStore:
    return CachedCappedBackfillForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedBackfillForecastQuery:
    """Selects capped backfill forecasts. Empty fields match all."""

    locale: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedBackfillForecast) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedBackfillForecast]) -> list[CappedBackfillForecast]:
        matched: list[CappedBackfillForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_backfill_forecasts(
    store: CappedBackfillForecastStore,
    query: CappedBackfillForecastQuery,
) -> list[CappedBackfillForecast]:
    return query.apply(store.list())


@dataclass
class CappedBackfillForecastService:
    """Moves capped backfill forecasts through their life cycle and keeps a journal of what it did."""

    store: CappedBackfillForecastStore
    validator: CappedBackfillForecastValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped backfill forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedBackfillForecastStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped backfill forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedBackfillForecastStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_backfill_forecast_service(
    store: CappedBackfillForecastStore,
    clock: Clock,
) -> CappedBackfillForecastService:
    return CappedBackfillForecastService(
        store=store,
        validator=default_capped_backfill_forecast_validator(),
        clock=clock,
        journal=[],
    )


def capped_backfill_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83839.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83839.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_capped_backfill_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-backfill-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_capped_backfill_forecast_code(code: str) -> str:
    """Puts a capped backfill forecast code in its canonical CBF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CBF-"):
        return clean
    return f"CBF-{clean.replace(' ', '-')}"


def summarize_rolling_throttle_drafts_for_forecast(items: list[RollingThrottleDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_capped_backfill_forecasts_from_draft(items: list[RollingThrottleDraft]) -> list[CappedBackfillForecast]:
    out: list[CappedBackfillForecast] = []
    for item in items:
        derived = new_capped_backfill_forecast(item.code + "-plan", item.label())
        out.append(derived)
    return out


def match_capped_backfill_forecast(item: CappedBackfillForecast) -> str:
    return normalize_rolling_throttle_preference_code(item.code)
