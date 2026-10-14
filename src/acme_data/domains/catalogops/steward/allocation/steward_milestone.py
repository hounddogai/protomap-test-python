"""Steward milestones: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StewardMilestoneStatus(StrEnum):
    """Where a steward milestone is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StewardMilestone:
    """A steward milestone. Its code is unique within a tenant."""

    code: str
    name: str
    expires_at: int
    revision: int
    budget: float
    retries: int
    watermark: int
    threshold: float
    ends_at: int
    owner_id: str
    status: StewardMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardMilestoneStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StewardMilestoneStatus) -> bool:
        match self.status:
            case StewardMilestoneStatus.CREATED:
                return next_ == StewardMilestoneStatus.RETIRED
            case StewardMilestoneStatus.VALIDATED:
                match next_:
                    case StewardMilestoneStatus.PUBLISHED | StewardMilestoneStatus.RETIRED:
                        return True
                return False
            case StewardMilestoneStatus.PUBLISHED:
                match next_:
                    case StewardMilestoneStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StewardMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_volume(self) -> float:
        return round(self.threshold * float(self.watermark), 2)

    def copy(self) -> StewardMilestone:
        return StewardMilestone(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            revision=self.revision,
            budget=self.budget,
            retries=self.retries,
            watermark=self.watermark,
            threshold=self.threshold,
            ends_at=self.ends_at,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_steward_milestone(code: str, name: str) -> StewardMilestone:
    """Starts a steward milestone in status created."""
    return StewardMilestone(
        code=code,
        name=name,
        expires_at=0,
        revision=0,
        budget=0.0,
        retries=0,
        watermark=0,
        threshold=0.0,
        ends_at=0,
        owner_id="",
        status=StewardMilestoneStatus.CREATED,
    )


class StewardMilestoneRule(Protocol):
    """A rule a steward milestone must pass. Check returns its problems, or none."""

    def check(self, item: StewardMilestone) -> list[str]: ...


@dataclass
class StewardMilestoneAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StewardMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class StewardMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: StewardMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardMilestoneRequiredNameRule:
    message: str

    def check(self, item: StewardMilestone) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardMilestoneBudgetRangeRule:
    min: float
    max: float

    def check(self, item: StewardMilestone) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StewardMilestoneRequiredCodeRule:
    message: str

    def check(self, item: StewardMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardMilestoneOwnerIdLengthRule:
    max_length: int

    def check(self, item: StewardMilestone) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardMilestoneValidator:
    """Runs every rule of a steward milestone."""

    rules: list[StewardMilestoneRule]

    def validate(self, item: StewardMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StewardMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_milestone_validator() -> StewardMilestoneValidator:
    return StewardMilestoneValidator(
        rules=[StewardMilestoneAllowedCodeRule(allowed=[]), StewardMilestoneCodeLengthRule(max_length=3600), StewardMilestoneRequiredNameRule(message="steward milestone needs this field"), StewardMilestoneBudgetRangeRule(min=3.3, max=2097.2), StewardMilestoneRequiredCodeRule(message="steward milestone needs an entry"), StewardMilestoneOwnerIdLengthRule(max_length=3600)],
    )


class StewardMilestoneStore(Protocol):
    """Keeps steward milestones by code."""

    def find(self, code: str) -> StewardMilestone | None: ...

    def save(self, item: StewardMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardMilestone]: ...


@dataclass
class MemoryStewardMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardMilestone]
    order: list[str]

    def find(self, code: str) -> StewardMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardMilestone) -> None:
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

    def list(self) -> list[StewardMilestone]:
        out: list[StewardMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_milestone_store() -> StewardMilestoneStore:
    return MemoryStewardMilestoneStore(items={}, order=[])


@dataclass
class CachedStewardMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardMilestoneStore
    entries: dict[str, StewardMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardMilestone]:
        return self.inner.list()


def new_cached_steward_milestone_store(
    inner: MemoryStewardMilestoneStore,
    ttl: int,
    clock: Clock,
) -> StewardMilestoneStore:
    return CachedStewardMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardMilestoneQuery:
    """Selects steward milestones. Empty fields match all."""

    name: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: StewardMilestone) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardMilestone]) -> list[StewardMilestone]:
        matched: list[StewardMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_milestones(store: StewardMilestoneStore, query: StewardMilestoneQuery) -> list[StewardMilestone]:
    return query.apply(store.list())


class StewardMilestoneAdjuster(Protocol):
    """One step of the steward milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardMilestone, value: float) -> float: ...


@dataclass
class RoundingStewardMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StewardMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredStewardMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StewardMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameStewardMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: StewardMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentStewardMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StewardMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StewardMilestoneEngine:
    """Runs the steward milestone steps in order and keeps a trace of each."""

    steps: list[StewardMilestoneAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StewardMilestone) -> float:
        current = item.effective_volume()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StewardMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_steward_milestone_engine() -> StewardMilestoneEngine:
    return StewardMilestoneEngine(
        steps=[RoundingStewardMilestoneAdjuster(step=0.05), TieredStewardMilestoneAdjuster(bounds=[9128.0, 9915.0], rates=[0.98, 0.93]), NameStewardMilestoneAdjuster(factors={"retail": 1.34}), PercentStewardMilestoneAdjuster(percent=11.5)],
        trace=[],
        floor=0.2,
        ceiling=49065.8,
    )


@dataclass
class StewardMilestoneView:
    """How screens and exports show a steward milestone."""

    code_text: str
    name: str
    expires_at: str
    revision: str
    budget: str
    retries: str
    watermark: str
    threshold: str
    ends_at: str
    owner_id: str
    status_label: str


def to_steward_milestone_view(item: StewardMilestone) -> StewardMilestoneView:
    return StewardMilestoneView(
        code_text=item.code,
        name=item.name,
        expires_at=str(item.expires_at),
        revision=str(item.revision),
        budget=format(item.budget, ".2f"),
        retries=str(item.retries),
        watermark=str(item.watermark),
        threshold=format(item.threshold, ".2f"),
        ends_at=str(item.ends_at),
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_steward_milestone_views(items: list[StewardMilestone]) -> list[StewardMilestoneView]:
    views: list[StewardMilestoneView] = []
    for item in items:
        views.append(to_steward_milestone_view(item))
    return views


def sum_steward_milestone_view(view: StewardMilestoneView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_revision = int(view.revision)
    parsed_budget = float(view.budget)
    return float(parsed_expires_at) + float(parsed_revision) + parsed_budget


@dataclass
class StewardMilestoneReport:
    """Totals of steward milestones by name."""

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


def build_steward_milestone_report(
    title: str,
    items: list[StewardMilestone],
    clock: Clock,
) -> StewardMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return StewardMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StewardMilestoneManager:
    """Moves steward milestones through their life cycle and keeps a journal of what it did."""

    store: StewardMilestoneStore
    validator: StewardMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: StewardMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(StewardMilestoneStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StewardMilestoneStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward milestone {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_steward_milestone_manager(store: StewardMilestoneStore, clock: Clock) -> StewardMilestoneManager:
    return StewardMilestoneManager(
        store=store,
        validator=default_steward_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_steward_milestone_engine(),
    )


def merge_steward_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def steward_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30149.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30149.0:
            break
        spent += amount
        accepted += 1
    return accepted
