"""Strict throttle baselines: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.bundle.global_throttle_slot import normalize_global_throttle_slot_code
from acme_data.domains.ingestion.throttle.bundle.regional_throttle_metric import RegionalThrottleMetric
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class StrictThrottleBaselineStatus(StrEnum):
    """Where a strict throttle baseline is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictThrottleBaseline:
    """A strict throttle baseline. Its code is unique within a tenant."""

    code: str
    name: str
    archived: bool
    capacity: int
    job_id: str
    batch_size: int
    discount: float
    accuracy: float
    drift: float
    retries: int
    threshold: float
    status: StrictThrottleBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictThrottleBaselineStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictThrottleBaselineStatus) -> bool:
        match self.status:
            case StrictThrottleBaselineStatus.OPEN:
                return next_ == StrictThrottleBaselineStatus.ARCHIVED
            case StrictThrottleBaselineStatus.IN_REVIEW:
                return next_ == StrictThrottleBaselineStatus.RESOLVED
            case StrictThrottleBaselineStatus.RESOLVED:
                match next_:
                    case StrictThrottleBaselineStatus.REOPENED:
                        return True
                return False
            case StrictThrottleBaselineStatus.REOPENED:
                return next_ == StrictThrottleBaselineStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictThrottleBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict throttle baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_load(self) -> float:
        return round(float(self.batch_size) + self.accuracy, 2)

    def copy(self) -> StrictThrottleBaseline:
        return StrictThrottleBaseline(
            code=self.code,
            name=self.name,
            archived=self.archived,
            capacity=self.capacity,
            job_id=self.job_id,
            batch_size=self.batch_size,
            discount=self.discount,
            accuracy=self.accuracy,
            drift=self.drift,
            retries=self.retries,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_throttle_baseline(code: str, name: str) -> StrictThrottleBaseline:
    """Starts a strict throttle baseline in status open."""
    return StrictThrottleBaseline(
        code=code,
        name=name,
        archived=False,
        capacity=0,
        job_id="",
        batch_size=0,
        discount=0.0,
        accuracy=0.0,
        drift=0.0,
        retries=0,
        threshold=0.0,
        status=StrictThrottleBaselineStatus.OPEN,
    )


class StrictThrottleBaselineRule(Protocol):
    """A rule a strict throttle baseline must pass. Check returns its problems, or none."""

    def check(self, item: StrictThrottleBaseline) -> list[str]: ...


@dataclass
class StrictThrottleBaselineCodeLengthRule:
    max_length: int

    def check(self, item: StrictThrottleBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictThrottleBaselineRequiredNameRule:
    message: str

    def check(self, item: StrictThrottleBaseline) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictThrottleBaselineArchivedGuardRule:
    limit: int

    def check(self, item: StrictThrottleBaseline) -> list[str]:
        if item.archived and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while archived"]
        return []


@dataclass
class StrictThrottleBaselineAllowedNameRule:
    allowed: list[str]

    def check(self, item: StrictThrottleBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is too long"]
        return []


@dataclass
class StrictThrottleBaselineRequiredCodeRule:
    message: str

    def check(self, item: StrictThrottleBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictThrottleBaselineValidator:
    """Runs every rule of a strict throttle baseline."""

    rules: list[StrictThrottleBaselineRule]

    def validate(self, item: StrictThrottleBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictThrottleBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictThrottleBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_throttle_baseline_validator() -> StrictThrottleBaselineValidator:
    return StrictThrottleBaselineValidator(
        rules=[StrictThrottleBaselineCodeLengthRule(max_length=1000), StrictThrottleBaselineRequiredNameRule(message="strict throttle baseline needs an entry"), StrictThrottleBaselineArchivedGuardRule(limit=255), StrictThrottleBaselineAllowedNameRule(allowed=["rolling", "seasonal", "tiered"]), StrictThrottleBaselineRequiredCodeRule(message="strict throttle baseline needs this field")],
    )


class StrictThrottleBaselineStore(Protocol):
    """Keeps strict throttle baselines by code."""

    def find(self, code: str) -> StrictThrottleBaseline | None: ...

    def save(self, item: StrictThrottleBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictThrottleBaseline]: ...


@dataclass
class MemoryStrictThrottleBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictThrottleBaseline]
    order: list[str]

    def find(self, code: str) -> StrictThrottleBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictThrottleBaseline) -> None:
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

    def list(self) -> list[StrictThrottleBaseline]:
        out: list[StrictThrottleBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_throttle_baseline_store() -> StrictThrottleBaselineStore:
    return MemoryStrictThrottleBaselineStore(items={}, order=[])


@dataclass
class CachedStrictThrottleBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictThrottleBaselineStore
    entries: dict[str, StrictThrottleBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictThrottleBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictThrottleBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictThrottleBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictThrottleBaseline]:
        return self.inner.list()


def new_cached_strict_throttle_baseline_store(
    inner: MemoryStrictThrottleBaselineStore,
    ttl: int,
    clock: Clock,
) -> StrictThrottleBaselineStore:
    return CachedStrictThrottleBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictThrottleBaselineQuery:
    """Selects strict throttle baselines. Empty fields match all."""

    name: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictThrottleBaseline) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictThrottleBaseline]) -> list[StrictThrottleBaseline]:
        matched: list[StrictThrottleBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_throttle_baselines(
    store: StrictThrottleBaselineStore,
    query: StrictThrottleBaselineQuery,
) -> list[StrictThrottleBaseline]:
    return query.apply(store.list())


@dataclass
class StrictThrottleBaselineView:
    """How screens and exports show a strict throttle baseline."""

    code_text: str
    name: str
    archived_text: str
    capacity: str
    job_id_text: str
    batch_size: str
    discount: str
    accuracy: str
    drift: str
    retries: str
    threshold: str
    status_label: str


def to_strict_throttle_baseline_view(item: StrictThrottleBaseline) -> StrictThrottleBaselineView:
    return StrictThrottleBaselineView(
        code_text=item.code,
        name=item.name,
        archived_text=f"{item.archived}",
        capacity=str(item.capacity),
        job_id_text=item.job_id,
        batch_size=str(item.batch_size),
        discount=format(item.discount, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        drift=format(item.drift, ".2f"),
        retries=str(item.retries),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_throttle_baseline_views(items: list[StrictThrottleBaseline]) -> list[StrictThrottleBaselineView]:
    views: list[StrictThrottleBaselineView] = []
    for item in items:
        views.append(to_strict_throttle_baseline_view(item))
    return views


def sum_strict_throttle_baseline_view(view: StrictThrottleBaselineView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_batch_size = int(view.batch_size)
    parsed_discount = float(view.discount)
    return float(parsed_capacity) + float(parsed_batch_size) + parsed_discount


@dataclass
class StrictThrottleBaselineWorkflow:
    """Moves strict throttle baselines through their life cycle and keeps a journal of what it did."""

    store: StrictThrottleBaselineStore
    validator: StrictThrottleBaselineValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict throttle baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictThrottleBaselineStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict throttle baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictThrottleBaselineStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_strict_throttle_baseline_workflow(
    store: StrictThrottleBaselineStore,
    clock: Clock,
) -> StrictThrottleBaselineWorkflow:
    return StrictThrottleBaselineWorkflow(
        store=store,
        validator=default_strict_throttle_baseline_validator(),
        clock=clock,
        journal=[],
    )


def normalize_strict_throttle_baseline_code(code: str) -> str:
    """Puts a strict throttle baseline code in its canonical STB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STB-"):
        return clean
    return f"STB-{clean.replace(' ', '-')}"


def merge_strict_throttle_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_throttle_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93999.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93999.0:
            break
        spent += amount
        accepted += 1
    return accepted


def strict_throttle_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_regional_throttle_metrics_for_baseline(items: list[RegionalThrottleMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_strict_throttle_baselines_from_metric(
    items: list[RegionalThrottleMetric],
) -> list[StrictThrottleBaseline]:
    out: list[StrictThrottleBaseline] = []
    for item in items:
        derived = new_strict_throttle_baseline(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def reconcile_strict_throttle_baseline(item: StrictThrottleBaseline) -> str:
    return normalize_global_throttle_slot_code(item.code)
