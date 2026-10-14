"""Profile forecasts: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.run_checkpoint.fallback_check_run_checkpoint import (
    FallbackCheckRunCheckpoint,
    normalize_fallback_check_run_checkpoint_code,
)
from acme_data.domains.quality.incident.cycle.incident_request import IncidentRequest
from acme_data.domains.quality.incident.cycle.scheduled_incident_cycle import classify_scheduled_incident_cycle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ProfileForecastStatus(StrEnum):
    """Where a profile forecast is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ProfileForecast:
    """The record of a profile forecast and its current status."""

    code: str
    title: str
    revision: int
    score: float
    cost: float
    created_at: int
    notes: str
    unit: str
    sample_rate: float
    active: bool
    status: ProfileForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileForecastStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ProfileForecastStatus) -> bool:
        match self.status:
            case ProfileForecastStatus.DRAFT:
                match next_:
                    case ProfileForecastStatus.PENDING | ProfileForecastStatus.SUSPENDED:
                        return True
                return False
            case ProfileForecastStatus.PENDING:
                return next_ == ProfileForecastStatus.CLOSED
            case ProfileForecastStatus.ACTIVE:
                match next_:
                    case ProfileForecastStatus.SUSPENDED | ProfileForecastStatus.CLOSED:
                        return True
                return False
            case ProfileForecastStatus.SUSPENDED:
                match next_:
                    case ProfileForecastStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ProfileForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_volume(self) -> float:
        return round(self.cost * float(self.revision), 2)

    def copy(self) -> ProfileForecast:
        return ProfileForecast(
            code=self.code,
            title=self.title,
            revision=self.revision,
            score=self.score,
            cost=self.cost,
            created_at=self.created_at,
            notes=self.notes,
            unit=self.unit,
            sample_rate=self.sample_rate,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_profile_forecast(code: str, title: str) -> ProfileForecast:
    """Starts a profile forecast in status draft."""
    return ProfileForecast(
        code=code,
        title=title,
        revision=0,
        score=0.0,
        cost=0.0,
        created_at=0,
        notes="",
        unit="",
        sample_rate=0.0,
        active=False,
        status=ProfileForecastStatus.DRAFT,
    )


class ProfileForecastRule(Protocol):
    """A rule a profile forecast must pass. Check returns its problems, or none."""

    def check(self, item: ProfileForecast) -> list[str]: ...


@dataclass
class ProfileForecastAllowedNotesRule:
    allowed: list[str]

    def check(self, item: ProfileForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is duplicated"]
        return []


@dataclass
class ProfileForecastNotesLengthRule:
    max_length: int

    def check(self, item: ProfileForecast) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileForecastActiveGuardRule:
    limit: int

    def check(self, item: ProfileForecast) -> list[str]:
        if item.active and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while active"]
        return []


@dataclass
class ProfileForecastValidator:
    """Runs every rule of a profile forecast."""

    rules: list[ProfileForecastRule]

    def validate(self, item: ProfileForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ProfileForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_forecast_validator() -> ProfileForecastValidator:
    return ProfileForecastValidator(
        rules=[ProfileForecastAllowedNotesRule(allowed=["regional", "default"]), ProfileForecastNotesLengthRule(max_length=80), ProfileForecastActiveGuardRule(limit=120)],
    )


class ProfileForecastStore(Protocol):
    """Keeps profile forecasts by code."""

    def find(self, code: str) -> ProfileForecast | None: ...

    def save(self, item: ProfileForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileForecast]: ...


@dataclass
class MemoryProfileForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileForecast]
    order: list[str]

    def find(self, code: str) -> ProfileForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileForecast) -> None:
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

    def list(self) -> list[ProfileForecast]:
        out: list[ProfileForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_forecast_store() -> ProfileForecastStore:
    return MemoryProfileForecastStore(items={}, order=[])


@dataclass
class CachedProfileForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileForecastStore
    entries: dict[str, ProfileForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileForecast]:
        return self.inner.list()


def new_cached_profile_forecast_store(
    inner: MemoryProfileForecastStore,
    ttl: int,
    clock: Clock,
) -> ProfileForecastStore:
    return CachedProfileForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileForecastQuery:
    """Selects profile forecasts. Empty fields match all."""

    unit: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileForecast) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileForecast]) -> list[ProfileForecast]:
        matched: list[ProfileForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_forecasts(store: ProfileForecastStore, query: ProfileForecastQuery) -> list[ProfileForecast]:
    return query.apply(store.list())


@dataclass
class ProfileForecastWorkflow:
    """Moves profile forecasts through their life cycle and keeps a journal of what it did."""

    store: ProfileForecastStore
    validator: ProfileForecastValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(ProfileForecastStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ProfileForecastStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_profile_forecast_workflow(store: ProfileForecastStore, clock: Clock) -> ProfileForecastWorkflow:
    return ProfileForecastWorkflow(
        store=store,
        validator=default_profile_forecast_validator(),
        clock=clock,
        journal=[],
    )


def profile_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def profile_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1841.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1841.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_profile_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_fallback_check_run_checkpoints_for_forecast(
    items: list[FallbackCheckRunCheckpoint],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_profile_forecasts_from_checkpoint(items: list[FallbackCheckRunCheckpoint]) -> list[ProfileForecast]:
    out: list[ProfileForecast] = []
    for item in items:
        derived = new_profile_forecast(item.code + "-plan", item.label())
        out.append(derived)
    return out


def settle_profile_forecast(item: ProfileForecast) -> str:
    return normalize_fallback_check_run_checkpoint_code(item.code)


def summarize_incident_requests_for_forecast(items: list[IncidentRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_profile_forecasts_from_request(items: list[IncidentRequest]) -> list[ProfileForecast]:
    out: list[ProfileForecast] = []
    for item in items:
        derived = new_profile_forecast(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_profile_forecast(item: ProfileForecast) -> str:
    return classify_scheduled_incident_cycle(item.effective_volume())
