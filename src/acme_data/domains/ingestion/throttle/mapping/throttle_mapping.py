"""Throttle mappings: the record, its validation rules, stores, views, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.score.connector_override import classify_connector_override
from acme_data.domains.ingestion.connector.score.connector_score import ConnectorScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ThrottleMappingStatus(StrEnum):
    """Where a throttle mapping is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ThrottleMapping:
    """The record of a throttle mapping and its current status."""

    code: str
    label: str
    column: str
    cost: float
    sample_rate: float
    bytes_scanned: int
    status: ThrottleMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleMappingStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ThrottleMappingStatus) -> bool:
        match self.status:
            case ThrottleMappingStatus.PLANNED:
                match next_:
                    case ThrottleMappingStatus.IN_PROGRESS | ThrottleMappingStatus.CANCELLED:
                        return True
                return False
            case ThrottleMappingStatus.SCHEDULED:
                return next_ == ThrottleMappingStatus.COMPLETED
            case ThrottleMappingStatus.IN_PROGRESS:
                match next_:
                    case ThrottleMappingStatus.COMPLETED:
                        return True
                return False
            case ThrottleMappingStatus.COMPLETED:
                return next_ == ThrottleMappingStatus.CANCELLED
        return False

    def move_to(self, next_: ThrottleMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_value(self) -> float:
        return round(self.sample_rate + float(self.bytes_scanned), 2)

    def copy(self) -> ThrottleMapping:
        return ThrottleMapping(
            code=self.code,
            label=self.label,
            column=self.column,
            cost=self.cost,
            sample_rate=self.sample_rate,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_throttle_mapping(code: str, label: str) -> ThrottleMapping:
    """Starts a throttle mapping in status planned."""
    return ThrottleMapping(
        code=code,
        label=label,
        column="",
        cost=0.0,
        sample_rate=0.0,
        bytes_scanned=0,
        status=ThrottleMappingStatus.PLANNED,
    )


class ThrottleMappingRule(Protocol):
    """A rule a throttle mapping must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleMapping) -> list[str]: ...


@dataclass
class ThrottleMappingCodeLengthRule:
    max_length: int

    def check(self, item: ThrottleMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleMappingLabelLengthRule:
    max_length: int

    def check(self, item: ThrottleMapping) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleMappingBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ThrottleMapping) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class ThrottleMappingRequiredLabelRule:
    message: str

    def check(self, item: ThrottleMapping) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleMappingCostRangeRule:
    min: float
    max: float

    def check(self, item: ThrottleMapping) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class ThrottleMappingRequiredCodeRule:
    message: str

    def check(self, item: ThrottleMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleMappingValidator:
    """Runs every rule of a throttle mapping."""

    rules: list[ThrottleMappingRule]

    def validate(self, item: ThrottleMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ThrottleMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_mapping_validator() -> ThrottleMappingValidator:
    return ThrottleMappingValidator(
        rules=[ThrottleMappingCodeLengthRule(max_length=120), ThrottleMappingLabelLengthRule(max_length=3600), ThrottleMappingBytesScannedRangeRule(min=64, max=1000), ThrottleMappingRequiredLabelRule(message="throttle mapping needs an entry"), ThrottleMappingCostRangeRule(min=3.2, max=1905.6), ThrottleMappingRequiredCodeRule(message="throttle mapping needs an entry")],
    )


class ThrottleMappingStore(Protocol):
    """Keeps throttle mappings by code."""

    def find(self, code: str) -> ThrottleMapping | None: ...

    def save(self, item: ThrottleMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleMapping]: ...


@dataclass
class MemoryThrottleMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleMapping]
    order: list[str]

    def find(self, code: str) -> ThrottleMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleMapping) -> None:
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

    def list(self) -> list[ThrottleMapping]:
        out: list[ThrottleMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_mapping_store() -> ThrottleMappingStore:
    return MemoryThrottleMappingStore(items={}, order=[])


@dataclass
class CachedThrottleMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleMappingStore
    entries: dict[str, ThrottleMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleMapping]:
        return self.inner.list()


def new_cached_throttle_mapping_store(
    inner: MemoryThrottleMappingStore,
    ttl: int,
    clock: Clock,
) -> ThrottleMappingStore:
    return CachedThrottleMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleMappingQuery:
    """Selects throttle mappings. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleMapping) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleMapping]) -> list[ThrottleMapping]:
        matched: list[ThrottleMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_mappings(store: ThrottleMappingStore, query: ThrottleMappingQuery) -> list[ThrottleMapping]:
    return query.apply(store.list())


@dataclass
class ThrottleMappingView:
    """How screens and exports show a throttle mapping."""

    code: str
    label_text: str
    column_text: str
    cost: str
    sample_rate: str
    bytes_scanned_text: str
    status_label: str


def to_throttle_mapping_view(item: ThrottleMapping) -> ThrottleMappingView:
    return ThrottleMappingView(
        code=truncate(item.code, 40),
        label_text=item.label,
        column_text=item.column,
        cost=format(item.cost, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_throttle_mapping_views(items: list[ThrottleMapping]) -> list[ThrottleMappingView]:
    views: list[ThrottleMappingView] = []
    for item in items:
        views.append(to_throttle_mapping_view(item))
    return views


def sum_throttle_mapping_view(view: ThrottleMappingView) -> float:
    parsed_cost = float(view.cost)
    parsed_sample_rate = float(view.sample_rate)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return parsed_cost + parsed_sample_rate + float(parsed_bytes_scanned)


@dataclass
class ThrottleMappingReport:
    """Totals of throttle mappings by label."""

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


def build_throttle_mapping_report(title: str, items: list[ThrottleMapping], clock: Clock) -> ThrottleMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return ThrottleMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ThrottleMappingWorkflow:
    """Moves throttle mappings through their life cycle and keeps a journal of what it did."""

    store: ThrottleMappingStore
    validator: ThrottleMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(ThrottleMappingStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ThrottleMappingStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_throttle_mapping_workflow(store: ThrottleMappingStore, clock: Clock) -> ThrottleMappingWorkflow:
    return ThrottleMappingWorkflow(
        store=store,
        validator=default_throttle_mapping_validator(),
        clock=clock,
        journal=[],
    )


def throttle_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89365.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89365.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_throttle_mapping(score: float) -> str:
    """Names the band a throttle mapping score falls in."""
    if score < 1.9:
        return "ok"
    if score < 5.2:
        return "watch"
    if score < 32.3:
        return "high"
    if score < 98.2:
        return "low"
    return "minimal"


def summarize_connector_scores_for_mapping(items: list[ConnectorScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_throttle_mappings_from_score(items: list[ConnectorScore]) -> list[ThrottleMapping]:
    out: list[ThrottleMapping] = []
    for item in items:
        derived = new_throttle_mapping(item.code + "-next", item.label())
        out.append(derived)
    return out


def reconcile_throttle_mapping(item: ThrottleMapping) -> str:
    return classify_connector_override(item.effective_value())
