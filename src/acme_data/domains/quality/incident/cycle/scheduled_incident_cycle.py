"""Scheduled incident cycles: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.run_checkpoint.check_run_bundle import check_run_bundle_weight
from acme_data.domains.quality.check_run.run_checkpoint.check_run_request import CheckRunRequest
from acme_data.domains.quality.incident.reservation.pending_incident_profile import (
    PendingIncidentProfile,
    pending_incident_profile_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class ScheduledIncidentCycleStatus(StrEnum):
    """Where a scheduled incident cycle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledIncidentCycle:
    """A scheduled incident cycle. Its code is unique within a tenant."""

    code: str
    label: str
    maximum: float
    grace_days: int
    title: str
    source: str
    score: float
    amount: float
    status: ScheduledIncidentCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledIncidentCycleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledIncidentCycleStatus) -> bool:
        match self.status:
            case ScheduledIncidentCycleStatus.NEW:
                match next_:
                    case ScheduledIncidentCycleStatus.DONE | ScheduledIncidentCycleStatus.FAILED:
                        return True
                return False
            case ScheduledIncidentCycleStatus.QUEUED:
                match next_:
                    case ScheduledIncidentCycleStatus.FAILED:
                        return True
                return False
            case ScheduledIncidentCycleStatus.RUNNING:
                return next_ == ScheduledIncidentCycleStatus.DONE
            case ScheduledIncidentCycleStatus.DONE:
                match next_:
                    case ScheduledIncidentCycleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledIncidentCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled incident cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'scheduled incident cycle'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.amount - self.score, 2)

    def copy(self) -> ScheduledIncidentCycle:
        return ScheduledIncidentCycle(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            grace_days=self.grace_days,
            title=self.title,
            source=self.source,
            score=self.score,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_scheduled_incident_cycle(code: str, label: str) -> ScheduledIncidentCycle:
    """Starts a scheduled incident cycle in status new."""
    return ScheduledIncidentCycle(
        code=code,
        label=label,
        maximum=0.0,
        grace_days=0,
        title="",
        source="",
        score=0.0,
        amount=0.0,
        status=ScheduledIncidentCycleStatus.NEW,
    )


class ScheduledIncidentCycleRule(Protocol):
    """A rule a scheduled incident cycle must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledIncidentCycle) -> list[str]: ...


@dataclass
class ScheduledIncidentCycleRequiredCodeRule:
    message: str

    def check(self, item: ScheduledIncidentCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledIncidentCycleMaximumRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledIncidentCycle) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class ScheduledIncidentCycleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ScheduledIncidentCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class ScheduledIncidentCycleRequiredLabelRule:
    message: str

    def check(self, item: ScheduledIncidentCycle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledIncidentCycleValidator:
    """Runs every rule of a scheduled incident cycle."""

    rules: list[ScheduledIncidentCycleRule]

    def validate(self, item: ScheduledIncidentCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledIncidentCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledIncidentCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_incident_cycle_validator() -> ScheduledIncidentCycleValidator:
    return ScheduledIncidentCycleValidator(
        rules=[ScheduledIncidentCycleRequiredCodeRule(message="scheduled incident cycle needs an entry"), ScheduledIncidentCycleMaximumRangeRule(min=2.2, max=2308.5), ScheduledIncidentCycleAllowedCodeRule(allowed=[]), ScheduledIncidentCycleRequiredLabelRule(message="scheduled incident cycle needs this field")],
    )


class ScheduledIncidentCycleStore(Protocol):
    """Keeps scheduled incident cycles by code."""

    def find(self, code: str) -> ScheduledIncidentCycle | None: ...

    def save(self, item: ScheduledIncidentCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledIncidentCycle]: ...


@dataclass
class MemoryScheduledIncidentCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledIncidentCycle]
    order: list[str]

    def find(self, code: str) -> ScheduledIncidentCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledIncidentCycle) -> None:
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

    def list(self) -> list[ScheduledIncidentCycle]:
        out: list[ScheduledIncidentCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_incident_cycle_store() -> ScheduledIncidentCycleStore:
    return MemoryScheduledIncidentCycleStore(items={}, order=[])


@dataclass
class CachedScheduledIncidentCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledIncidentCycleStore
    entries: dict[str, ScheduledIncidentCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledIncidentCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledIncidentCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledIncidentCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledIncidentCycle]:
        return self.inner.list()


def new_cached_scheduled_incident_cycle_store(
    inner: MemoryScheduledIncidentCycleStore,
    ttl: int,
    clock: Clock,
) -> ScheduledIncidentCycleStore:
    return CachedScheduledIncidentCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledIncidentCycleQuery:
    """Selects scheduled incident cycles. Empty fields match all."""

    source: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledIncidentCycle) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledIncidentCycle]) -> list[ScheduledIncidentCycle]:
        matched: list[ScheduledIncidentCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_incident_cycles(
    store: ScheduledIncidentCycleStore,
    query: ScheduledIncidentCycleQuery,
) -> list[ScheduledIncidentCycle]:
    return query.apply(store.list())


@dataclass
class ScheduledIncidentCycleView:
    """How screens and exports show a scheduled incident cycle."""

    code: str
    label: str
    maximum: str
    grace_days_text: str
    title_text: str
    source_text: str
    score_text: str
    amount_text: str
    status_label: str


def to_scheduled_incident_cycle_view(item: ScheduledIncidentCycle) -> ScheduledIncidentCycleView:
    return ScheduledIncidentCycleView(
        code=item.code,
        label=item.label,
        maximum=format(item.maximum, ".2f"),
        grace_days_text=str(item.grace_days),
        title_text=item.title,
        source_text=item.source,
        score_text=format(item.score, ".2f"),
        amount_text=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_incident_cycle_views(items: list[ScheduledIncidentCycle]) -> list[ScheduledIncidentCycleView]:
    views: list[ScheduledIncidentCycleView] = []
    for item in items:
        views.append(to_scheduled_incident_cycle_view(item))
    return views


def sum_scheduled_incident_cycle_view(view: ScheduledIncidentCycleView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_grace_days = int(view.grace_days_text)
    parsed_score = float(view.score_text)
    return parsed_maximum + float(parsed_grace_days) + parsed_score


@dataclass
class ScheduledIncidentCycleService:
    """Moves scheduled incident cycles through their life cycle and keeps a journal of what it did."""

    store: ScheduledIncidentCycleStore
    validator: ScheduledIncidentCycleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled incident cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledIncidentCycleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled incident cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledIncidentCycleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_incident_cycle_service(
    store: ScheduledIncidentCycleStore,
    clock: Clock,
) -> ScheduledIncidentCycleService:
    return ScheduledIncidentCycleService(
        store=store,
        validator=default_scheduled_incident_cycle_validator(),
        clock=clock,
        journal=[],
    )


def normalize_scheduled_incident_cycle_code(code: str) -> str:
    """Puts a scheduled incident cycle code in its canonical SIC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SIC-"):
        return clean
    return f"SIC-{clean.replace(' ', '-')}"


def scheduled_incident_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 66257.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 66257.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_scheduled_incident_cycle(score: float) -> str:
    """Names the band a scheduled incident cycle score falls in."""
    if score < 43.3:
        return "critical"
    if score < 97.8:
        return "medium"
    return "elevated"


def scheduled_incident_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def summarize_check_run_requests_for_cycle(items: list[CheckRunRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_scheduled_incident_cycles_from_request(items: list[CheckRunRequest]) -> list[ScheduledIncidentCycle]:
    out: list[ScheduledIncidentCycle] = []
    for item in items:
        derived = new_scheduled_incident_cycle(item.code + "-draft", item.label())
        out.append(derived)
    return out


def estimate_scheduled_incident_cycle(item: ScheduledIncidentCycle) -> float:
    return check_run_bundle_weight(4, True)


def summarize_pending_incident_profiles_for_cycle(items: list[PendingIncidentProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_scheduled_incident_cycles_from_profile(
    items: list[PendingIncidentProfile],
) -> list[ScheduledIncidentCycle]:
    out: list[ScheduledIncidentCycle] = []
    for item in items:
        derived = new_scheduled_incident_cycle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_scheduled_incident_cycle(item: ScheduledIncidentCycle) -> float:
    return pending_incident_profile_weight(9, True)
