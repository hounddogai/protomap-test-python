"""Adaptive notebook milestones: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveNotebookMilestoneStatus(StrEnum):
    """Where a adaptive notebook milestone is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveNotebookMilestone:
    """One adaptive notebook milestone, with what the planners need to act on it."""

    code: str
    name: str
    unit: str
    region: str
    owner_id: str
    summary: str
    checksum: str
    feature_name: str
    amount: float
    status: AdaptiveNotebookMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveNotebookMilestoneStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveNotebookMilestoneStatus) -> bool:
        match self.status:
            case AdaptiveNotebookMilestoneStatus.PROPOSED:
                return next_ == AdaptiveNotebookMilestoneStatus.REJECTED or next_ == AdaptiveNotebookMilestoneStatus.WITHDRAWN
            case AdaptiveNotebookMilestoneStatus.APPROVED:
                return next_ == AdaptiveNotebookMilestoneStatus.REJECTED
            case AdaptiveNotebookMilestoneStatus.REJECTED:
                return next_ == AdaptiveNotebookMilestoneStatus.WITHDRAWN
        return False

    def move_to(self, next_: AdaptiveNotebookMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive notebook milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> AdaptiveNotebookMilestone:
        return AdaptiveNotebookMilestone(
            code=self.code,
            name=self.name,
            unit=self.unit,
            region=self.region,
            owner_id=self.owner_id,
            summary=self.summary,
            checksum=self.checksum,
            feature_name=self.feature_name,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_adaptive_notebook_milestone(code: str, name: str) -> AdaptiveNotebookMilestone:
    """Starts a adaptive notebook milestone in status proposed."""
    return AdaptiveNotebookMilestone(
        code=code,
        name=name,
        unit="",
        region="",
        owner_id="",
        summary="",
        checksum="",
        feature_name="",
        amount=0.0,
        status=AdaptiveNotebookMilestoneStatus.PROPOSED,
    )


class AdaptiveNotebookMilestoneRule(Protocol):
    """A rule a adaptive notebook milestone must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveNotebookMilestone) -> list[str]: ...


@dataclass
class AdaptiveNotebookMilestoneRequiredRegionRule:
    message: str

    def check(self, item: AdaptiveNotebookMilestone) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveNotebookMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveNotebookMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveNotebookMilestoneAllowedUnitRule:
    allowed: list[str]

    def check(self, item: AdaptiveNotebookMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is inconsistent"]
        return []


@dataclass
class AdaptiveNotebookMilestoneNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveNotebookMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveNotebookMilestoneRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveNotebookMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveNotebookMilestoneRequiredNameRule:
    message: str

    def check(self, item: AdaptiveNotebookMilestone) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveNotebookMilestoneValidator:
    """Runs every rule of a adaptive notebook milestone."""

    rules: list[AdaptiveNotebookMilestoneRule]

    def validate(self, item: AdaptiveNotebookMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveNotebookMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveNotebookMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_notebook_milestone_validator() -> AdaptiveNotebookMilestoneValidator:
    return AdaptiveNotebookMilestoneValidator(
        rules=[AdaptiveNotebookMilestoneRequiredRegionRule(message="adaptive notebook milestone needs a value"), AdaptiveNotebookMilestoneCodePrefixRule(prefix="REF"), AdaptiveNotebookMilestoneAllowedUnitRule(allowed=["adaptive", "batched"]), AdaptiveNotebookMilestoneNameLengthRule(max_length=1000), AdaptiveNotebookMilestoneRequiredCodeRule(message="adaptive notebook milestone needs an entry"), AdaptiveNotebookMilestoneRequiredNameRule(message="adaptive notebook milestone needs this field")],
    )


class AdaptiveNotebookMilestoneStore(Protocol):
    """Keeps adaptive notebook milestones by code."""

    def find(self, code: str) -> AdaptiveNotebookMilestone | None: ...

    def save(self, item: AdaptiveNotebookMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveNotebookMilestone]: ...


@dataclass
class MemoryAdaptiveNotebookMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveNotebookMilestone]
    order: list[str]

    def find(self, code: str) -> AdaptiveNotebookMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveNotebookMilestone) -> None:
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

    def list(self) -> list[AdaptiveNotebookMilestone]:
        out: list[AdaptiveNotebookMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_notebook_milestone_store() -> AdaptiveNotebookMilestoneStore:
    return MemoryAdaptiveNotebookMilestoneStore(items={}, order=[])


@dataclass
class CachedAdaptiveNotebookMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveNotebookMilestoneStore
    entries: dict[str, AdaptiveNotebookMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveNotebookMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveNotebookMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveNotebookMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveNotebookMilestone]:
        return self.inner.list()


def new_cached_adaptive_notebook_milestone_store(
    inner: MemoryAdaptiveNotebookMilestoneStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveNotebookMilestoneStore:
    return CachedAdaptiveNotebookMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveNotebookMilestoneQuery:
    """Selects adaptive notebook milestones. Empty fields match all."""

    unit: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveNotebookMilestone) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveNotebookMilestone]) -> list[AdaptiveNotebookMilestone]:
        matched: list[AdaptiveNotebookMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_notebook_milestones(
    store: AdaptiveNotebookMilestoneStore,
    query: AdaptiveNotebookMilestoneQuery,
) -> list[AdaptiveNotebookMilestone]:
    return query.apply(store.list())


@dataclass
class AdaptiveNotebookMilestoneReport:
    """Totals of adaptive notebook milestones by unit."""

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


def build_adaptive_notebook_milestone_report(
    title: str,
    items: list[AdaptiveNotebookMilestone],
    clock: Clock,
) -> AdaptiveNotebookMilestoneReport:
    groups: dict[str, list[AdaptiveNotebookMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveNotebookMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return AdaptiveNotebookMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_notebook_milestone_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_adaptive_notebook_milestone_code(code: str) -> str:
    """Puts a adaptive notebook milestone code in its canonical ANM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ANM-"):
        return clean
    return f"ANM-{clean.replace(' ', '-')}"


def adaptive_notebook_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def classify_adaptive_notebook_milestone(score: float) -> str:
    """Names the band a adaptive notebook milestone score falls in."""
    if score < 37.0:
        return "critical"
    if score < 45.9:
        return "high"
    if score < 88.2:
        return "watch"
    return "medium"
