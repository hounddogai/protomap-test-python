"""Exposure milestones: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExposureMilestoneStatus(StrEnum):
    """Where a exposure milestone is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ExposureMilestone:
    """A exposure milestone as the exposure team keeps it."""

    code: str
    title: str
    attributes: dict[str, str]
    cost: float
    locale: str
    attempts: int
    retries: int
    description: str
    region: str
    status: ExposureMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureMilestoneStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ExposureMilestoneStatus) -> bool:
        match self.status:
            case ExposureMilestoneStatus.IDLE:
                match next_:
                    case ExposureMilestoneStatus.READY:
                        return True
                return False
            case ExposureMilestoneStatus.WARMING:
                return next_ == ExposureMilestoneStatus.DRAINING
            case ExposureMilestoneStatus.READY:
                return next_ == ExposureMilestoneStatus.DRAINING
            case ExposureMilestoneStatus.DRAINING:
                return next_ == ExposureMilestoneStatus.STOPPED
        return False

    def move_to(self, next_: ExposureMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(self.cost * float(self.retries), 2)

    def copy(self) -> ExposureMilestone:
        return ExposureMilestone(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            cost=self.cost,
            locale=self.locale,
            attempts=self.attempts,
            retries=self.retries,
            description=self.description,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_exposure_milestone(code: str, title: str) -> ExposureMilestone:
    """Starts a exposure milestone in status idle."""
    return ExposureMilestone(
        code=code,
        title=title,
        attributes={},
        cost=0.0,
        locale="",
        attempts=0,
        retries=0,
        description="",
        region="",
        status=ExposureMilestoneStatus.IDLE,
    )


class ExposureMilestoneRule(Protocol):
    """A rule a exposure milestone must pass. Check returns its problems, or none."""

    def check(self, item: ExposureMilestone) -> list[str]: ...


@dataclass
class ExposureMilestoneRequiredCodeRule:
    message: str

    def check(self, item: ExposureMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: ExposureMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExposureMilestoneAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ExposureMilestone) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExposureMilestoneValidator:
    """Runs every rule of a exposure milestone."""

    rules: list[ExposureMilestoneRule]

    def validate(self, item: ExposureMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExposureMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_milestone_validator() -> ExposureMilestoneValidator:
    return ExposureMilestoneValidator(
        rules=[ExposureMilestoneRequiredCodeRule(message="exposure milestone needs an entry"), ExposureMilestoneCodePrefixRule(prefix="ACM"), ExposureMilestoneAttemptsRangeRule(min=16, max=120)],
    )


class ExposureMilestoneStore(Protocol):
    """Keeps exposure milestones by code."""

    def find(self, code: str) -> ExposureMilestone | None: ...

    def save(self, item: ExposureMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureMilestone]: ...


@dataclass
class MemoryExposureMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureMilestone]
    order: list[str]

    def find(self, code: str) -> ExposureMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureMilestone) -> None:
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

    def list(self) -> list[ExposureMilestone]:
        out: list[ExposureMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_milestone_store() -> ExposureMilestoneStore:
    return MemoryExposureMilestoneStore(items={}, order=[])


@dataclass
class CachedExposureMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureMilestoneStore
    entries: dict[str, ExposureMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureMilestone]:
        return self.inner.list()


def new_cached_exposure_milestone_store(
    inner: MemoryExposureMilestoneStore,
    ttl: int,
    clock: Clock,
) -> ExposureMilestoneStore:
    return CachedExposureMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureMilestoneQuery:
    """Selects exposure milestones. Empty fields match all."""

    locale: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureMilestone) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureMilestone]) -> list[ExposureMilestone]:
        matched: list[ExposureMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_milestones(
    store: ExposureMilestoneStore,
    query: ExposureMilestoneQuery,
) -> list[ExposureMilestone]:
    return query.apply(store.list())


@dataclass
class ExposureMilestoneReport:
    """Totals of exposure milestones by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_exposure_milestone_report(
    title: str,
    items: list[ExposureMilestone],
    clock: Clock,
) -> ExposureMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return ExposureMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExposureMilestoneService:
    """Moves exposure milestones through their life cycle and keeps a journal of what it did."""

    store: ExposureMilestoneStore
    validator: ExposureMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExposureMilestoneStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExposureMilestoneStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_exposure_milestone_service(store: ExposureMilestoneStore, clock: Clock) -> ExposureMilestoneService:
    return ExposureMilestoneService(
        store=store,
        validator=default_exposure_milestone_validator(),
        clock=clock,
        journal=[],
    )


def exposure_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def exposure_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27401.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27401.0:
            break
        spent += amount
        accepted += 1
    return accepted


def exposure_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
