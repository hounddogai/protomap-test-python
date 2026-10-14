"""Primary variant plans: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryVariantPlanStatus(StrEnum):
    """Where a primary variant plan is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryVariantPlan:
    """A primary variant plan as the variant team keeps it."""

    code: str
    label: str
    title: str
    score: float
    floor_value: float
    limit: int
    checksum: str
    status: PrimaryVariantPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryVariantPlanStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryVariantPlanStatus) -> bool:
        match self.status:
            case PrimaryVariantPlanStatus.NEW:
                match next_:
                    case PrimaryVariantPlanStatus.QUEUED | PrimaryVariantPlanStatus.RUNNING:
                        return True
                return False
            case PrimaryVariantPlanStatus.QUEUED:
                match next_:
                    case PrimaryVariantPlanStatus.RUNNING | PrimaryVariantPlanStatus.DONE:
                        return True
                return False
            case PrimaryVariantPlanStatus.RUNNING:
                return next_ == PrimaryVariantPlanStatus.DONE
            case PrimaryVariantPlanStatus.DONE:
                match next_:
                    case PrimaryVariantPlanStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryVariantPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary variant plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'primary variant plan'} {self.code}"

    def projected_total(self) -> float:
        return round(self.floor_value * float(self.limit), 2)

    def copy(self) -> PrimaryVariantPlan:
        return PrimaryVariantPlan(
            code=self.code,
            label=self.label,
            title=self.title,
            score=self.score,
            floor_value=self.floor_value,
            limit=self.limit,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_variant_plan(code: str, label: str) -> PrimaryVariantPlan:
    """Starts a primary variant plan in status new."""
    return PrimaryVariantPlan(
        code=code,
        label=label,
        title="",
        score=0.0,
        floor_value=0.0,
        limit=0,
        checksum="",
        status=PrimaryVariantPlanStatus.NEW,
    )


class PrimaryVariantPlanRule(Protocol):
    """A rule a primary variant plan must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryVariantPlan) -> list[str]: ...


@dataclass
class PrimaryVariantPlanRequiredLabelRule:
    message: str

    def check(self, item: PrimaryVariantPlan) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryVariantPlanRequiredTitleRule:
    message: str

    def check(self, item: PrimaryVariantPlan) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryVariantPlanLimitRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryVariantPlan) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class PrimaryVariantPlanValidator:
    """Runs every rule of a primary variant plan."""

    rules: list[PrimaryVariantPlanRule]

    def validate(self, item: PrimaryVariantPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryVariantPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryVariantPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_variant_plan_validator() -> PrimaryVariantPlanValidator:
    return PrimaryVariantPlanValidator(
        rules=[PrimaryVariantPlanRequiredLabelRule(message="primary variant plan needs a value"), PrimaryVariantPlanRequiredTitleRule(message="primary variant plan needs an entry"), PrimaryVariantPlanLimitRangeRule(min=16, max=1000)],
    )


class PrimaryVariantPlanStore(Protocol):
    """Keeps primary variant plans by code."""

    def find(self, code: str) -> PrimaryVariantPlan | None: ...

    def save(self, item: PrimaryVariantPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryVariantPlan]: ...


@dataclass
class MemoryPrimaryVariantPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryVariantPlan]
    order: list[str]

    def find(self, code: str) -> PrimaryVariantPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryVariantPlan) -> None:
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

    def list(self) -> list[PrimaryVariantPlan]:
        out: list[PrimaryVariantPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_variant_plan_store() -> PrimaryVariantPlanStore:
    return MemoryPrimaryVariantPlanStore(items={}, order=[])


@dataclass
class CachedPrimaryVariantPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryVariantPlanStore
    entries: dict[str, PrimaryVariantPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryVariantPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryVariantPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryVariantPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryVariantPlan]:
        return self.inner.list()


def new_cached_primary_variant_plan_store(
    inner: MemoryPrimaryVariantPlanStore,
    ttl: int,
    clock: Clock,
) -> PrimaryVariantPlanStore:
    return CachedPrimaryVariantPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryVariantPlanQuery:
    """Selects primary variant plans. Empty fields match all."""

    label: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryVariantPlan) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryVariantPlan]) -> list[PrimaryVariantPlan]:
        matched: list[PrimaryVariantPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_variant_plans(
    store: PrimaryVariantPlanStore,
    query: PrimaryVariantPlanQuery,
) -> list[PrimaryVariantPlan]:
    return query.apply(store.list())


@dataclass
class PrimaryVariantPlanReport:
    """Totals of primary variant plans by label."""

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


def build_primary_variant_plan_report(
    title: str,
    items: list[PrimaryVariantPlan],
    clock: Clock,
) -> PrimaryVariantPlanReport:
    groups: dict[str, list[PrimaryVariantPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryVariantPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return PrimaryVariantPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryVariantPlanCoordinator:
    """Moves primary variant plans through their life cycle and keeps a journal of what it did."""

    store: PrimaryVariantPlanStore
    validator: PrimaryVariantPlanValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary variant plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryVariantPlanStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary variant plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryVariantPlanStatus.FAILED)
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


def new_primary_variant_plan_coordinator(
    store: PrimaryVariantPlanStore,
    clock: Clock,
) -> PrimaryVariantPlanCoordinator:
    return PrimaryVariantPlanCoordinator(
        store=store,
        validator=default_primary_variant_plan_validator(),
        clock=clock,
        journal=[],
    )


def classify_primary_variant_plan(score: float) -> str:
    """Names the band a primary variant plan score falls in."""
    if score < 89.8:
        return "medium"
    if score < 99.4:
        return "high"
    return "elevated"


def merge_primary_variant_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_variant_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39971.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39971.0:
            break
        spent += amount
        accepted += 1
    return accepted
