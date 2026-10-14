"""Domain milestones: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DomainMilestoneStatus(StrEnum):
    """Where a domain milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DomainMilestone:
    """One domain milestone, with what the planners need to act on it."""

    code: str
    label: str
    discount: float
    visible: bool
    limit: int
    status: DomainMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DomainMilestoneStatus) -> bool:
        match self.status:
            case DomainMilestoneStatus.NEW:
                match next_:
                    case DomainMilestoneStatus.QUEUED | DomainMilestoneStatus.RUNNING:
                        return True
                return False
            case DomainMilestoneStatus.QUEUED:
                return next_ == DomainMilestoneStatus.RUNNING or next_ == DomainMilestoneStatus.FAILED
            case DomainMilestoneStatus.RUNNING:
                return next_ == DomainMilestoneStatus.FAILED
            case DomainMilestoneStatus.DONE:
                match next_:
                    case DomainMilestoneStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: DomainMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_total(self) -> float:
        return round(self.discount * float(self.limit), 2)

    def copy(self) -> DomainMilestone:
        return DomainMilestone(
            code=self.code,
            label=self.label,
            discount=self.discount,
            visible=self.visible,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_domain_milestone(code: str, label: str) -> DomainMilestone:
    """Starts a domain milestone in status new."""
    return DomainMilestone(
        code=code,
        label=label,
        discount=0.0,
        visible=False,
        limit=0,
        status=DomainMilestoneStatus.NEW,
    )


class DomainMilestoneRule(Protocol):
    """A rule a domain milestone must pass. Check returns its problems, or none."""

    def check(self, item: DomainMilestone) -> list[str]: ...


@dataclass
class DomainMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: DomainMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainMilestoneRequiredCodeRule:
    message: str

    def check(self, item: DomainMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainMilestoneAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DomainMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class DomainMilestoneValidator:
    """Runs every rule of a domain milestone."""

    rules: list[DomainMilestoneRule]

    def validate(self, item: DomainMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DomainMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_milestone_validator() -> DomainMilestoneValidator:
    return DomainMilestoneValidator(
        rules=[DomainMilestoneCodeLengthRule(max_length=86400), DomainMilestoneRequiredCodeRule(message="domain milestone needs this field"), DomainMilestoneAllowedCodeRule(allowed=["lenient", "pending"])],
    )


class DomainMilestoneStore(Protocol):
    """Keeps domain milestones by code."""

    def find(self, code: str) -> DomainMilestone | None: ...

    def save(self, item: DomainMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainMilestone]: ...


@dataclass
class MemoryDomainMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainMilestone]
    order: list[str]

    def find(self, code: str) -> DomainMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainMilestone) -> None:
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

    def list(self) -> list[DomainMilestone]:
        out: list[DomainMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_milestone_store() -> DomainMilestoneStore:
    return MemoryDomainMilestoneStore(items={}, order=[])


@dataclass
class CachedDomainMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainMilestoneStore
    entries: dict[str, DomainMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainMilestone]:
        return self.inner.list()


def new_cached_domain_milestone_store(
    inner: MemoryDomainMilestoneStore,
    ttl: int,
    clock: Clock,
) -> DomainMilestoneStore:
    return CachedDomainMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainMilestoneQuery:
    """Selects domain milestones. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: DomainMilestone) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainMilestone]) -> list[DomainMilestone]:
        matched: list[DomainMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_milestones(store: DomainMilestoneStore, query: DomainMilestoneQuery) -> list[DomainMilestone]:
    return query.apply(store.list())


class DomainMilestoneFactor(Protocol):
    """One step of the domain milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainMilestone, value: float) -> float: ...


@dataclass
class LabelDomainMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: DomainMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredDomainMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DomainMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentDomainMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DomainMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DomainMilestoneEngine:
    """Runs the domain milestone steps in order and keeps a trace of each."""

    steps: list[DomainMilestoneFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DomainMilestone) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DomainMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_domain_milestone_engine() -> DomainMilestoneEngine:
    return DomainMilestoneEngine(
        steps=[LabelDomainMilestoneAdjuster(factors={"retail": 1.03, "east": 1.29}), TieredDomainMilestoneAdjuster(bounds=[78.0, 5554.0, 8053.0, 9096.0], rates=[0.91, 1.05, 1.11, 1.11]), PercentDomainMilestoneAdjuster(percent=-0.3)],
        trace=[],
        floor=4.0,
        ceiling=24526.2,
    )


@dataclass
class DomainMilestoneReport:
    """Totals of domain milestones by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_domain_milestone_report(title: str, items: list[DomainMilestone], clock: Clock) -> DomainMilestoneReport:
    groups: dict[str, list[DomainMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DomainMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return DomainMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DomainMilestoneManager:
    """Moves domain milestones through their life cycle and keeps a journal of what it did."""

    store: DomainMilestoneStore
    validator: DomainMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: DomainMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(DomainMilestoneStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DomainMilestoneStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain milestone {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_domain_milestone_manager(store: DomainMilestoneStore, clock: Clock) -> DomainMilestoneManager:
    return DomainMilestoneManager(
        store=store,
        validator=default_domain_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_domain_milestone_engine(),
    )


def normalize_domain_milestone_code(code: str) -> str:
    """Puts a domain milestone code in its canonical DM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DM-"):
        return clean
    return f"DM-{clean.replace(' ', '-')}"


def domain_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
