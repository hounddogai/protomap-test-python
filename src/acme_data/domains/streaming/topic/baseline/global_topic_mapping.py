"""Global topic mappings: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.entry.global_schema_request import (
    GlobalSchemaRequest,
    global_schema_request_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalTopicMappingStatus(StrEnum):
    """Where a global topic mapping is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalTopicMapping:
    """A global topic mapping. Its code is unique within a tenant."""

    code: str
    title: str
    pinned: bool
    checksum: str
    drift: float
    priority: int
    quantity: int
    status: GlobalTopicMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalTopicMappingStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalTopicMappingStatus) -> bool:
        match self.status:
            case GlobalTopicMappingStatus.NEW:
                match next_:
                    case GlobalTopicMappingStatus.QUEUED | GlobalTopicMappingStatus.FAILED:
                        return True
                return False
            case GlobalTopicMappingStatus.QUEUED:
                return next_ == GlobalTopicMappingStatus.DONE or next_ == GlobalTopicMappingStatus.FAILED
            case GlobalTopicMappingStatus.RUNNING:
                match next_:
                    case GlobalTopicMappingStatus.DONE | GlobalTopicMappingStatus.FAILED:
                        return True
                return False
            case GlobalTopicMappingStatus.DONE:
                match next_:
                    case GlobalTopicMappingStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalTopicMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global topic mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_load(self) -> float:
        return round(float(self.priority) + float(self.quantity), 2)

    def copy(self) -> GlobalTopicMapping:
        return GlobalTopicMapping(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            checksum=self.checksum,
            drift=self.drift,
            priority=self.priority,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_topic_mapping(code: str, title: str) -> GlobalTopicMapping:
    """Starts a global topic mapping in status new."""
    return GlobalTopicMapping(
        code=code,
        title=title,
        pinned=False,
        checksum="",
        drift=0.0,
        priority=0,
        quantity=0,
        status=GlobalTopicMappingStatus.NEW,
    )


class GlobalTopicMappingRule(Protocol):
    """A rule a global topic mapping must pass. Check returns its problems, or none."""

    def check(self, item: GlobalTopicMapping) -> list[str]: ...


@dataclass
class GlobalTopicMappingChecksumLengthRule:
    max_length: int

    def check(self, item: GlobalTopicMapping) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalTopicMappingRequiredTitleRule:
    message: str

    def check(self, item: GlobalTopicMapping) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalTopicMappingTitleLengthRule:
    max_length: int

    def check(self, item: GlobalTopicMapping) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalTopicMappingValidator:
    """Runs every rule of a global topic mapping."""

    rules: list[GlobalTopicMappingRule]

    def validate(self, item: GlobalTopicMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalTopicMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalTopicMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_topic_mapping_validator() -> GlobalTopicMappingValidator:
    return GlobalTopicMappingValidator(
        rules=[GlobalTopicMappingChecksumLengthRule(max_length=80), GlobalTopicMappingRequiredTitleRule(message="global topic mapping needs this field"), GlobalTopicMappingTitleLengthRule(max_length=86400)],
    )


class GlobalTopicMappingStore(Protocol):
    """Keeps global topic mappings by code."""

    def find(self, code: str) -> GlobalTopicMapping | None: ...

    def save(self, item: GlobalTopicMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalTopicMapping]: ...


@dataclass
class MemoryGlobalTopicMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalTopicMapping]
    order: list[str]

    def find(self, code: str) -> GlobalTopicMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalTopicMapping) -> None:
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

    def list(self) -> list[GlobalTopicMapping]:
        out: list[GlobalTopicMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_topic_mapping_store() -> GlobalTopicMappingStore:
    return MemoryGlobalTopicMappingStore(items={}, order=[])


@dataclass
class CachedGlobalTopicMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalTopicMappingStore
    entries: dict[str, GlobalTopicMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalTopicMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalTopicMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalTopicMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalTopicMapping]:
        return self.inner.list()


def new_cached_global_topic_mapping_store(
    inner: MemoryGlobalTopicMappingStore,
    ttl: int,
    clock: Clock,
) -> GlobalTopicMappingStore:
    return CachedGlobalTopicMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalTopicMappingQuery:
    """Selects global topic mappings. Empty fields match all."""

    title: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalTopicMapping) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalTopicMapping]) -> list[GlobalTopicMapping]:
        matched: list[GlobalTopicMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_topic_mappings(
    store: GlobalTopicMappingStore,
    query: GlobalTopicMappingQuery,
) -> list[GlobalTopicMapping]:
    return query.apply(store.list())


class GlobalTopicMappingAdjuster(Protocol):
    """One step of the global topic mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalTopicMapping, value: float) -> float: ...


@dataclass
class CapGlobalTopicMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalTopicMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingGlobalTopicMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalTopicMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentGlobalTopicMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalTopicMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlobalTopicMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalTopicMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredGlobalTopicMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalTopicMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalTopicMappingEngine:
    """Runs the global topic mapping steps in order and keeps a trace of each."""

    steps: list[GlobalTopicMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalTopicMapping) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[GlobalTopicMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_topic_mapping_engine() -> GlobalTopicMappingEngine:
    return GlobalTopicMappingEngine(
        steps=[CapGlobalTopicMappingAdjuster(cap=46497.0), RoundingGlobalTopicMappingAdjuster(step=0.05), PercentGlobalTopicMappingAdjuster(percent=6.6), MinimumGlobalTopicMappingAdjuster(minimum=45.6), TieredGlobalTopicMappingAdjuster(bounds=[1381.0, 2593.0], rates=[0.83, 0.94])],
        trace=[],
        floor=0.2,
        ceiling=8057.0,
    )


@dataclass
class GlobalTopicMappingView:
    """How screens and exports show a global topic mapping."""

    code_text: str
    title_text: str
    pinned: str
    checksum_text: str
    drift_text: str
    priority_text: str
    quantity_text: str
    status_label: str


def to_global_topic_mapping_view(item: GlobalTopicMapping) -> GlobalTopicMappingView:
    return GlobalTopicMappingView(
        code_text=item.code,
        title_text=item.title,
        pinned=f"{item.pinned}",
        checksum_text=item.checksum,
        drift_text=format(item.drift, ".2f"),
        priority_text=str(item.priority),
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_global_topic_mapping_views(items: list[GlobalTopicMapping]) -> list[GlobalTopicMappingView]:
    views: list[GlobalTopicMappingView] = []
    for item in items:
        views.append(to_global_topic_mapping_view(item))
    return views


def sum_global_topic_mapping_view(view: GlobalTopicMappingView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_priority = int(view.priority_text)
    parsed_quantity = int(view.quantity_text)
    return parsed_drift + float(parsed_priority) + float(parsed_quantity)


@dataclass
class GlobalTopicMappingReport:
    """Totals of global topic mappings by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_global_topic_mapping_report(
    title: str,
    items: list[GlobalTopicMapping],
    clock: Clock,
) -> GlobalTopicMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return GlobalTopicMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalTopicMappingDesk:
    """Moves global topic mappings through their life cycle and keeps a journal of what it did."""

    store: GlobalTopicMappingStore
    validator: GlobalTopicMappingValidator
    clock: Clock
    journal: list[str]
    engine: GlobalTopicMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global topic mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalTopicMappingStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global topic mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalTopicMappingStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global topic mapping {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_global_topic_mapping_desk(store: GlobalTopicMappingStore, clock: Clock) -> GlobalTopicMappingDesk:
    return GlobalTopicMappingDesk(
        store=store,
        validator=default_global_topic_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_global_topic_mapping_engine(),
    )


def merge_global_topic_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_topic_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71337.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71337.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_topic_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def global_topic_mapping_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_global_schema_requests_for_mapping(items: list[GlobalSchemaRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_global_topic_mappings_from_request(items: list[GlobalSchemaRequest]) -> list[GlobalTopicMapping]:
    out: list[GlobalTopicMapping] = []
    for item in items:
        derived = new_global_topic_mapping(item.code + "-draft", item.label())
        out.append(derived)
    return out


def project_global_topic_mapping(item: GlobalTopicMapping) -> str:
    return global_schema_request_bucket(item.net_load())
