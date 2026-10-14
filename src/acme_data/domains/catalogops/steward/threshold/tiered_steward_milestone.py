"""Tiered steward milestones: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredStewardMilestoneStatus(StrEnum):
    """Where a tiered steward milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredStewardMilestone:
    """A tiered steward milestone. Its code is unique within a tenant."""

    code: str
    title: str
    starts_at: int
    unit: str
    score: float
    status: TieredStewardMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredStewardMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredStewardMilestoneStatus) -> bool:
        match self.status:
            case TieredStewardMilestoneStatus.NEW:
                match next_:
                    case TieredStewardMilestoneStatus.QUEUED:
                        return True
                return False
            case TieredStewardMilestoneStatus.QUEUED:
                match next_:
                    case TieredStewardMilestoneStatus.FAILED:
                        return True
                return False
            case TieredStewardMilestoneStatus.RUNNING:
                return next_ == TieredStewardMilestoneStatus.DONE or next_ == TieredStewardMilestoneStatus.FAILED
            case TieredStewardMilestoneStatus.DONE:
                return next_ == TieredStewardMilestoneStatus.FAILED
        return False

    def move_to(self, next_: TieredStewardMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered steward milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_load(self) -> float:
        return round(self.score + float(self.starts_at), 2)

    def copy(self) -> TieredStewardMilestone:
        return TieredStewardMilestone(
            code=self.code,
            title=self.title,
            starts_at=self.starts_at,
            unit=self.unit,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_tiered_steward_milestone(code: str, title: str) -> TieredStewardMilestone:
    """Starts a tiered steward milestone in status new."""
    return TieredStewardMilestone(
        code=code,
        title=title,
        starts_at=0,
        unit="",
        score=0.0,
        status=TieredStewardMilestoneStatus.NEW,
    )


class TieredStewardMilestoneRule(Protocol):
    """A rule a tiered steward milestone must pass. Check returns its problems, or none."""

    def check(self, item: TieredStewardMilestone) -> list[str]: ...


@dataclass
class TieredStewardMilestoneRequiredTitleRule:
    message: str

    def check(self, item: TieredStewardMilestone) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredStewardMilestoneStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredStewardMilestone) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class TieredStewardMilestoneRequiredUnitRule:
    message: str

    def check(self, item: TieredStewardMilestone) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredStewardMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: TieredStewardMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredStewardMilestoneAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredStewardMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class TieredStewardMilestoneValidator:
    """Runs every rule of a tiered steward milestone."""

    rules: list[TieredStewardMilestoneRule]

    def validate(self, item: TieredStewardMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredStewardMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredStewardMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_steward_milestone_validator() -> TieredStewardMilestoneValidator:
    return TieredStewardMilestoneValidator(
        rules=[TieredStewardMilestoneRequiredTitleRule(message="tiered steward milestone needs an entry"), TieredStewardMilestoneStartsAtRangeRule(min=64, max=86400), TieredStewardMilestoneRequiredUnitRule(message="tiered steward milestone needs this field"), TieredStewardMilestoneCodeLengthRule(max_length=64), TieredStewardMilestoneAllowedCodeRule(allowed=["strict"])],
    )


class TieredStewardMilestoneStore(Protocol):
    """Keeps tiered steward milestones by code."""

    def find(self, code: str) -> TieredStewardMilestone | None: ...

    def save(self, item: TieredStewardMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredStewardMilestone]: ...


@dataclass
class MemoryTieredStewardMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredStewardMilestone]
    order: list[str]

    def find(self, code: str) -> TieredStewardMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredStewardMilestone) -> None:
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

    def list(self) -> list[TieredStewardMilestone]:
        out: list[TieredStewardMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_steward_milestone_store() -> TieredStewardMilestoneStore:
    return MemoryTieredStewardMilestoneStore(items={}, order=[])


@dataclass
class CachedTieredStewardMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredStewardMilestoneStore
    entries: dict[str, TieredStewardMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredStewardMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredStewardMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredStewardMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredStewardMilestone]:
        return self.inner.list()


def new_cached_tiered_steward_milestone_store(
    inner: MemoryTieredStewardMilestoneStore,
    ttl: int,
    clock: Clock,
) -> TieredStewardMilestoneStore:
    return CachedTieredStewardMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredStewardMilestoneQuery:
    """Selects tiered steward milestones. Empty fields match all."""

    unit: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredStewardMilestone) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredStewardMilestone]) -> list[TieredStewardMilestone]:
        matched: list[TieredStewardMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_steward_milestones(
    store: TieredStewardMilestoneStore,
    query: TieredStewardMilestoneQuery,
) -> list[TieredStewardMilestone]:
    return query.apply(store.list())


@dataclass
class TieredStewardMilestoneReport:
    """Totals of tiered steward milestones by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_tiered_steward_milestone_report(
    title: str,
    items: list[TieredStewardMilestone],
    clock: Clock,
) -> TieredStewardMilestoneReport:
    groups: dict[str, list[TieredStewardMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredStewardMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return TieredStewardMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredStewardMilestoneWorkflow:
    """Moves tiered steward milestones through their life cycle and keeps a journal of what it did."""

    store: TieredStewardMilestoneStore
    validator: TieredStewardMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered steward milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredStewardMilestoneStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered steward milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredStewardMilestoneStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_tiered_steward_milestone_workflow(
    store: TieredStewardMilestoneStore,
    clock: Clock,
) -> TieredStewardMilestoneWorkflow:
    return TieredStewardMilestoneWorkflow(
        store=store,
        validator=default_tiered_steward_milestone_validator(),
        clock=clock,
        journal=[],
    )


def classify_tiered_steward_milestone(score: float) -> str:
    """Names the band a tiered steward milestone score falls in."""
    if score < 9.8:
        return "ok"
    if score < 15.8:
        return "watch"
    if score < 75.8:
        return "medium"
    if score < 81.9:
        return "high"
    return "elevated"


def tiered_steward_milestone_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_tiered_steward_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-steward-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_steward_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2414.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2414.0:
            break
        spent += amount
        accepted += 1
    return accepted
