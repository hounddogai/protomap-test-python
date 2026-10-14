"""Idle cluster mappings: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.score.budget_item import classify_budget_item
from acme_data.domains.costops.budget.score.budget_score import BudgetScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IdleClusterMappingStatus(StrEnum):
    """Where a idle cluster mapping is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class IdleClusterMapping:
    """A idle cluster mapping as the idle cluster team keeps it."""

    code: str
    title: str
    ratio: float
    unit: str
    priority: int
    archived: bool
    created_at: int
    pinned: bool
    feature_name: str
    status: IdleClusterMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterMappingStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterMappingStatus) -> bool:
        match self.status:
            case IdleClusterMappingStatus.CREATED:
                return next_ == IdleClusterMappingStatus.RETIRED
            case IdleClusterMappingStatus.VALIDATED:
                match next_:
                    case IdleClusterMappingStatus.PUBLISHED | IdleClusterMappingStatus.RETIRED:
                        return True
                return False
            case IdleClusterMappingStatus.PUBLISHED:
                match next_:
                    case IdleClusterMappingStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'idle cluster mapping'} {self.code}"

    def net_total(self) -> float:
        return round(self.ratio * float(self.priority), 2)

    def copy(self) -> IdleClusterMapping:
        return IdleClusterMapping(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            unit=self.unit,
            priority=self.priority,
            archived=self.archived,
            created_at=self.created_at,
            pinned=self.pinned,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_idle_cluster_mapping(code: str, title: str) -> IdleClusterMapping:
    """Starts a idle cluster mapping in status created."""
    return IdleClusterMapping(
        code=code,
        title=title,
        ratio=0.0,
        unit="",
        priority=0,
        archived=False,
        created_at=0,
        pinned=False,
        feature_name="",
        status=IdleClusterMappingStatus.CREATED,
    )


class IdleClusterMappingRule(Protocol):
    """A rule a idle cluster mapping must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterMapping) -> list[str]: ...


@dataclass
class IdleClusterMappingPriorityRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterMapping) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterMappingRequiredTitleRule:
    message: str

    def check(self, item: IdleClusterMapping) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterMappingRequiredUnitRule:
    message: str

    def check(self, item: IdleClusterMapping) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterMappingTitleLengthRule:
    max_length: int

    def check(self, item: IdleClusterMapping) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterMappingValidator:
    """Runs every rule of a idle cluster mapping."""

    rules: list[IdleClusterMappingRule]

    def validate(self, item: IdleClusterMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IdleClusterMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_mapping_validator() -> IdleClusterMappingValidator:
    return IdleClusterMappingValidator(
        rules=[IdleClusterMappingPriorityRangeRule(min=64, max=120), IdleClusterMappingRequiredTitleRule(message="idle cluster mapping needs this field"), IdleClusterMappingRequiredUnitRule(message="idle cluster mapping needs an entry"), IdleClusterMappingTitleLengthRule(max_length=1000)],
    )


class IdleClusterMappingStore(Protocol):
    """Keeps idle cluster mappings by code."""

    def find(self, code: str) -> IdleClusterMapping | None: ...

    def save(self, item: IdleClusterMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterMapping]: ...


@dataclass
class MemoryIdleClusterMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterMapping]
    order: list[str]

    def find(self, code: str) -> IdleClusterMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterMapping) -> None:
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

    def list(self) -> list[IdleClusterMapping]:
        out: list[IdleClusterMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_mapping_store() -> IdleClusterMappingStore:
    return MemoryIdleClusterMappingStore(items={}, order=[])


@dataclass
class CachedIdleClusterMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterMappingStore
    entries: dict[str, IdleClusterMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterMapping]:
        return self.inner.list()


def new_cached_idle_cluster_mapping_store(
    inner: MemoryIdleClusterMappingStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterMappingStore:
    return CachedIdleClusterMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class IdleClusterMappingQuery:
    """Selects idle cluster mappings. Empty fields match all."""

    unit: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterMapping) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterMapping]) -> list[IdleClusterMapping]:
        matched: list[IdleClusterMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_mappings(
    store: IdleClusterMappingStore,
    query: IdleClusterMappingQuery,
) -> list[IdleClusterMapping]:
    return query.apply(store.list())


@dataclass
class IdleClusterMappingView:
    """How screens and exports show a idle cluster mapping."""

    code: str
    title: str
    ratio: str
    unit_text: str
    priority: str
    archived: str
    created_at: str
    pinned: str
    feature_name: str
    status_label: str


def to_idle_cluster_mapping_view(item: IdleClusterMapping) -> IdleClusterMappingView:
    return IdleClusterMappingView(
        code=item.code,
        title=item.title,
        ratio=format(item.ratio, ".2f"),
        unit_text=item.unit,
        priority=str(item.priority),
        archived=f"{item.archived}",
        created_at=str(item.created_at),
        pinned=f"{item.pinned}",
        feature_name=truncate(item.feature_name, 120),
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_mapping_views(items: list[IdleClusterMapping]) -> list[IdleClusterMappingView]:
    views: list[IdleClusterMappingView] = []
    for item in items:
        views.append(to_idle_cluster_mapping_view(item))
    return views


def sum_idle_cluster_mapping_view(view: IdleClusterMappingView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_priority = int(view.priority)
    parsed_created_at = int(view.created_at)
    return parsed_ratio + float(parsed_priority) + float(parsed_created_at)


@dataclass
class IdleClusterMappingReport:
    """Totals of idle cluster mappings by unit."""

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


def build_idle_cluster_mapping_report(
    title: str,
    items: list[IdleClusterMapping],
    clock: Clock,
) -> IdleClusterMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return IdleClusterMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IdleClusterMappingService:
    """Moves idle cluster mappings through their life cycle and keeps a journal of what it did."""

    store: IdleClusterMappingStore
    validator: IdleClusterMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterMappingStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterMappingStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_idle_cluster_mapping_service(store: IdleClusterMappingStore, clock: Clock) -> IdleClusterMappingService:
    return IdleClusterMappingService(
        store=store,
        validator=default_idle_cluster_mapping_validator(),
        clock=clock,
        journal=[],
    )


def normalize_idle_cluster_mapping_code(code: str) -> str:
    """Puts a idle cluster mapping code in its canonical ICM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ICM-"):
        return clean
    return f"ICM-{clean.replace(' ', '-')}"


def merge_idle_cluster_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def idle_cluster_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def probe_idle_cluster_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_budget_scores_for_mapping(items: list[BudgetScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_idle_cluster_mappings_from_score(items: list[BudgetScore]) -> list[IdleClusterMapping]:
    out: list[IdleClusterMapping] = []
    for item in items:
        derived = new_idle_cluster_mapping(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_idle_cluster_mapping(item: IdleClusterMapping) -> str:
    return classify_budget_item(item.net_total())
