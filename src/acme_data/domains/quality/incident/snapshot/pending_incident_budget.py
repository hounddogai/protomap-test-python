"""Pending incident budgets: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingIncidentBudgetStatus(StrEnum):
    """Where a pending incident budget is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingIncidentBudget:
    """One pending incident budget, with what the planners need to act on it."""

    code: str
    title: str
    description: str
    visible: bool
    owner_id: str
    freshness_hours: int
    accuracy: float
    notes: str
    created_at: int
    checksum: str
    status: PendingIncidentBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingIncidentBudgetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingIncidentBudgetStatus) -> bool:
        match self.status:
            case PendingIncidentBudgetStatus.IDLE:
                match next_:
                    case PendingIncidentBudgetStatus.WARMING:
                        return True
                return False
            case PendingIncidentBudgetStatus.WARMING:
                return next_ == PendingIncidentBudgetStatus.DRAINING or next_ == PendingIncidentBudgetStatus.STOPPED
            case PendingIncidentBudgetStatus.READY:
                return next_ == PendingIncidentBudgetStatus.STOPPED
            case PendingIncidentBudgetStatus.DRAINING:
                return next_ == PendingIncidentBudgetStatus.STOPPED
        return False

    def move_to(self, next_: PendingIncidentBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending incident budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'pending incident budget'} {self.code}"

    def projected_load(self) -> float:
        return round(self.accuracy - float(self.created_at), 2)

    def copy(self) -> PendingIncidentBudget:
        return PendingIncidentBudget(
            code=self.code,
            title=self.title,
            description=self.description,
            visible=self.visible,
            owner_id=self.owner_id,
            freshness_hours=self.freshness_hours,
            accuracy=self.accuracy,
            notes=self.notes,
            created_at=self.created_at,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_incident_budget(code: str, title: str) -> PendingIncidentBudget:
    """Starts a pending incident budget in status idle."""
    return PendingIncidentBudget(
        code=code,
        title=title,
        description="",
        visible=False,
        owner_id="",
        freshness_hours=0,
        accuracy=0.0,
        notes="",
        created_at=0,
        checksum="",
        status=PendingIncidentBudgetStatus.IDLE,
    )


class PendingIncidentBudgetRule(Protocol):
    """A rule a pending incident budget must pass. Check returns its problems, or none."""

    def check(self, item: PendingIncidentBudget) -> list[str]: ...


@dataclass
class PendingIncidentBudgetCodePrefixRule:
    prefix: str

    def check(self, item: PendingIncidentBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingIncidentBudgetOwnerIdLengthRule:
    max_length: int

    def check(self, item: PendingIncidentBudget) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingIncidentBudgetAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: PendingIncidentBudget) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingIncidentBudgetCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PendingIncidentBudget) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class PendingIncidentBudgetRequiredDescriptionRule:
    message: str

    def check(self, item: PendingIncidentBudget) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingIncidentBudgetVisibleGuardRule:
    limit: int

    def check(self, item: PendingIncidentBudget) -> list[str]:
        if item.visible and item.freshness_hours > self.limit:
            return [f"freshness hours {item.freshness_hours} exceeds {self.limit} while visible"]
        return []


@dataclass
class PendingIncidentBudgetValidator:
    """Runs every rule of a pending incident budget."""

    rules: list[PendingIncidentBudgetRule]

    def validate(self, item: PendingIncidentBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingIncidentBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingIncidentBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_incident_budget_validator() -> PendingIncidentBudgetValidator:
    return PendingIncidentBudgetValidator(
        rules=[PendingIncidentBudgetCodePrefixRule(prefix="Q"), PendingIncidentBudgetOwnerIdLengthRule(max_length=16), PendingIncidentBudgetAccuracyRangeRule(min=6.0, max=4197.3), PendingIncidentBudgetCreatedAtRangeRule(min=255, max=3600), PendingIncidentBudgetRequiredDescriptionRule(message="pending incident budget needs a value"), PendingIncidentBudgetVisibleGuardRule(limit=80)],
    )


class PendingIncidentBudgetStore(Protocol):
    """Keeps pending incident budgets by code."""

    def find(self, code: str) -> PendingIncidentBudget | None: ...

    def save(self, item: PendingIncidentBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingIncidentBudget]: ...


@dataclass
class MemoryPendingIncidentBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingIncidentBudget]
    order: list[str]

    def find(self, code: str) -> PendingIncidentBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingIncidentBudget) -> None:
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

    def list(self) -> list[PendingIncidentBudget]:
        out: list[PendingIncidentBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_incident_budget_store() -> PendingIncidentBudgetStore:
    return MemoryPendingIncidentBudgetStore(items={}, order=[])


@dataclass
class CachedPendingIncidentBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingIncidentBudgetStore
    entries: dict[str, PendingIncidentBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingIncidentBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingIncidentBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingIncidentBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingIncidentBudget]:
        return self.inner.list()


def new_cached_pending_incident_budget_store(
    inner: MemoryPendingIncidentBudgetStore,
    ttl: int,
    clock: Clock,
) -> PendingIncidentBudgetStore:
    return CachedPendingIncidentBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingIncidentBudgetQuery:
    """Selects pending incident budgets. Empty fields match all."""

    title: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingIncidentBudget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingIncidentBudget]) -> list[PendingIncidentBudget]:
        matched: list[PendingIncidentBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_incident_budgets(
    store: PendingIncidentBudgetStore,
    query: PendingIncidentBudgetQuery,
) -> list[PendingIncidentBudget]:
    return query.apply(store.list())


class PendingIncidentBudgetAdjuster(Protocol):
    """One step of the pending incident budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingIncidentBudget, value: float) -> float: ...


@dataclass
class RoundingPendingIncidentBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingIncidentBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedPendingIncidentBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingIncidentBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPendingIncidentBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingIncidentBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPendingIncidentBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingIncidentBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingIncidentBudgetEngine:
    """Runs the pending incident budget steps in order and keeps a trace of each."""

    steps: list[PendingIncidentBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingIncidentBudget) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingIncidentBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_incident_budget_engine(flags: Registry) -> PendingIncidentBudgetEngine:
    return PendingIncidentBudgetEngine(
        steps=[RoundingPendingIncidentBudgetAdjuster(step=0.1), FlaggedPendingIncidentBudgetAdjuster(flags=flags, flag="pending-incident-budget-global", percent=-1.4), TieredPendingIncidentBudgetAdjuster(bounds=[1208.0, 8545.0], rates=[0.84, 1.07]), CapPendingIncidentBudgetAdjuster(cap=26144.0)],
        trace=[],
        floor=4.8,
        ceiling=50821.3,
    )


@dataclass
class PendingIncidentBudgetView:
    """How screens and exports show a pending incident budget."""

    code: str
    title_text: str
    description_text: str
    visible: str
    owner_id_text: str
    freshness_hours: str
    accuracy_text: str
    notes: str
    created_at: str
    checksum: str
    status_label: str


def to_pending_incident_budget_view(item: PendingIncidentBudget) -> PendingIncidentBudgetView:
    return PendingIncidentBudgetView(
        code=item.code,
        title_text=truncate(item.title, 64),
        description_text=truncate(item.description, 40),
        visible=f"{item.visible}",
        owner_id_text=item.owner_id,
        freshness_hours=str(item.freshness_hours),
        accuracy_text=format(item.accuracy, ".2f"),
        notes=item.notes,
        created_at=str(item.created_at),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_pending_incident_budget_views(items: list[PendingIncidentBudget]) -> list[PendingIncidentBudgetView]:
    views: list[PendingIncidentBudgetView] = []
    for item in items:
        views.append(to_pending_incident_budget_view(item))
    return views


def sum_pending_incident_budget_view(view: PendingIncidentBudgetView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_accuracy = float(view.accuracy_text)
    parsed_created_at = int(view.created_at)
    return float(parsed_freshness_hours) + parsed_accuracy + float(parsed_created_at)


@dataclass
class PendingIncidentBudgetService:
    """Moves pending incident budgets through their life cycle and keeps a journal of what it did."""

    store: PendingIncidentBudgetStore
    validator: PendingIncidentBudgetValidator
    clock: Clock
    journal: list[str]
    engine: PendingIncidentBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending incident budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingIncidentBudgetStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending incident budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingIncidentBudgetStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending incident budget {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_pending_incident_budget_service(
    store: PendingIncidentBudgetStore,
    clock: Clock,
    flags: Registry,
) -> PendingIncidentBudgetService:
    return PendingIncidentBudgetService(
        store=store,
        validator=default_pending_incident_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_incident_budget_engine(flags),
    )


def probe_pending_incident_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-incident-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_pending_incident_budget(score: float) -> str:
    """Names the band a pending incident budget score falls in."""
    if score < 25.8:
        return "critical"
    if score < 25.8:
        return "low"
    return "elevated"
