"""Pending evaluation milestones: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingEvaluationMilestoneStatus(StrEnum):
    """Where a pending evaluation milestone is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingEvaluationMilestone:
    """A pending evaluation milestone. Its code is unique within a tenant."""

    code: str
    name: str
    external_ref: str
    approved: bool
    minimum: float
    grace_days: int
    status: PendingEvaluationMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingEvaluationMilestoneStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingEvaluationMilestoneStatus) -> bool:
        match self.status:
            case PendingEvaluationMilestoneStatus.OPEN:
                match next_:
                    case PendingEvaluationMilestoneStatus.IN_REVIEW:
                        return True
                return False
            case PendingEvaluationMilestoneStatus.IN_REVIEW:
                match next_:
                    case PendingEvaluationMilestoneStatus.RESOLVED:
                        return True
                return False
            case PendingEvaluationMilestoneStatus.RESOLVED:
                return next_ == PendingEvaluationMilestoneStatus.ARCHIVED
            case PendingEvaluationMilestoneStatus.REOPENED:
                return next_ == PendingEvaluationMilestoneStatus.ARCHIVED
        return False

    def move_to(self, next_: PendingEvaluationMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending evaluation milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_total(self) -> float:
        return round(float(self.grace_days) - self.minimum, 2)

    def copy(self) -> PendingEvaluationMilestone:
        return PendingEvaluationMilestone(
            code=self.code,
            name=self.name,
            external_ref=self.external_ref,
            approved=self.approved,
            minimum=self.minimum,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_evaluation_milestone(code: str, name: str) -> PendingEvaluationMilestone:
    """Starts a pending evaluation milestone in status open."""
    return PendingEvaluationMilestone(
        code=code,
        name=name,
        external_ref="",
        approved=False,
        minimum=0.0,
        grace_days=0,
        status=PendingEvaluationMilestoneStatus.OPEN,
    )


class PendingEvaluationMilestoneRule(Protocol):
    """A rule a pending evaluation milestone must pass. Check returns its problems, or none."""

    def check(self, item: PendingEvaluationMilestone) -> list[str]: ...


@dataclass
class PendingEvaluationMilestoneNameLengthRule:
    max_length: int

    def check(self, item: PendingEvaluationMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingEvaluationMilestoneGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: PendingEvaluationMilestone) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingEvaluationMilestoneMinimumRangeRule:
    min: float
    max: float

    def check(self, item: PendingEvaluationMilestone) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class PendingEvaluationMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: PendingEvaluationMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingEvaluationMilestoneValidator:
    """Runs every rule of a pending evaluation milestone."""

    rules: list[PendingEvaluationMilestoneRule]

    def validate(self, item: PendingEvaluationMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingEvaluationMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingEvaluationMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_evaluation_milestone_validator() -> PendingEvaluationMilestoneValidator:
    return PendingEvaluationMilestoneValidator(
        rules=[PendingEvaluationMilestoneNameLengthRule(max_length=86400), PendingEvaluationMilestoneGraceDaysRangeRule(min=120, max=120), PendingEvaluationMilestoneMinimumRangeRule(min=6.4, max=3681.0), PendingEvaluationMilestoneCodeLengthRule(max_length=64)],
    )


class PendingEvaluationMilestoneStore(Protocol):
    """Keeps pending evaluation milestones by code."""

    def find(self, code: str) -> PendingEvaluationMilestone | None: ...

    def save(self, item: PendingEvaluationMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingEvaluationMilestone]: ...


@dataclass
class MemoryPendingEvaluationMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingEvaluationMilestone]
    order: list[str]

    def find(self, code: str) -> PendingEvaluationMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingEvaluationMilestone) -> None:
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

    def list(self) -> list[PendingEvaluationMilestone]:
        out: list[PendingEvaluationMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_evaluation_milestone_store() -> PendingEvaluationMilestoneStore:
    return MemoryPendingEvaluationMilestoneStore(items={}, order=[])


@dataclass
class CachedPendingEvaluationMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingEvaluationMilestoneStore
    entries: dict[str, PendingEvaluationMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingEvaluationMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingEvaluationMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingEvaluationMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingEvaluationMilestone]:
        return self.inner.list()


def new_cached_pending_evaluation_milestone_store(
    inner: MemoryPendingEvaluationMilestoneStore,
    ttl: int,
    clock: Clock,
) -> PendingEvaluationMilestoneStore:
    return CachedPendingEvaluationMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingEvaluationMilestoneQuery:
    """Selects pending evaluation milestones. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingEvaluationMilestone) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingEvaluationMilestone]) -> list[PendingEvaluationMilestone]:
        matched: list[PendingEvaluationMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_evaluation_milestones(
    store: PendingEvaluationMilestoneStore,
    query: PendingEvaluationMilestoneQuery,
) -> list[PendingEvaluationMilestone]:
    return query.apply(store.list())


@dataclass
class PendingEvaluationMilestoneReport:
    """Totals of pending evaluation milestones by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_pending_evaluation_milestone_report(
    title: str,
    items: list[PendingEvaluationMilestone],
    clock: Clock,
) -> PendingEvaluationMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return PendingEvaluationMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingEvaluationMilestoneDesk:
    """Moves pending evaluation milestones through their life cycle and keeps a journal of what it did."""

    store: PendingEvaluationMilestoneStore
    validator: PendingEvaluationMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending evaluation milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingEvaluationMilestoneStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending evaluation milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingEvaluationMilestoneStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_pending_evaluation_milestone_desk(
    store: PendingEvaluationMilestoneStore,
    clock: Clock,
) -> PendingEvaluationMilestoneDesk:
    return PendingEvaluationMilestoneDesk(
        store=store,
        validator=default_pending_evaluation_milestone_validator(),
        clock=clock,
        journal=[],
    )


def probe_pending_evaluation_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-evaluation-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_evaluation_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_evaluation_milestone_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_pending_evaluation_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
