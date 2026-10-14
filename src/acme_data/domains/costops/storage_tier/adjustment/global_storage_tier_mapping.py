"""Global storage tier mappings: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalStorageTierMappingStatus(StrEnum):
    """Where a global storage tier mapping is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalStorageTierMapping:
    """A global storage tier mapping. Its code is unique within a tenant."""

    code: str
    label: str
    capacity: int
    bytes_scanned: int
    approved: bool
    summary: str
    accuracy: float
    phone: str
    status: GlobalStorageTierMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalStorageTierMappingStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalStorageTierMappingStatus) -> bool:
        match self.status:
            case GlobalStorageTierMappingStatus.DRAFT:
                return next_ == GlobalStorageTierMappingStatus.SUSPENDED
            case GlobalStorageTierMappingStatus.PENDING:
                match next_:
                    case GlobalStorageTierMappingStatus.ACTIVE | GlobalStorageTierMappingStatus.SUSPENDED:
                        return True
                return False
            case GlobalStorageTierMappingStatus.ACTIVE:
                return next_ == GlobalStorageTierMappingStatus.SUSPENDED or next_ == GlobalStorageTierMappingStatus.CLOSED
            case GlobalStorageTierMappingStatus.SUSPENDED:
                return next_ == GlobalStorageTierMappingStatus.CLOSED
        return False

    def move_to(self, next_: GlobalStorageTierMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global storage tier mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_load(self) -> float:
        return round(float(self.capacity) + self.accuracy, 2)

    def copy(self) -> GlobalStorageTierMapping:
        return GlobalStorageTierMapping(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            bytes_scanned=self.bytes_scanned,
            approved=self.approved,
            summary=self.summary,
            accuracy=self.accuracy,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_storage_tier_mapping(code: str, label: str) -> GlobalStorageTierMapping:
    """Starts a global storage tier mapping in status draft."""
    return GlobalStorageTierMapping(
        code=code,
        label=label,
        capacity=0,
        bytes_scanned=0,
        approved=False,
        summary="",
        accuracy=0.0,
        phone="",
        status=GlobalStorageTierMappingStatus.DRAFT,
    )


class GlobalStorageTierMappingRule(Protocol):
    """A rule a global storage tier mapping must pass. Check returns its problems, or none."""

    def check(self, item: GlobalStorageTierMapping) -> list[str]: ...


@dataclass
class GlobalStorageTierMappingRequiredCodeRule:
    message: str

    def check(self, item: GlobalStorageTierMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalStorageTierMappingRequiredLabelRule:
    message: str

    def check(self, item: GlobalStorageTierMapping) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalStorageTierMappingAllowedCodeRule:
    allowed: list[str]

    def check(self, item: GlobalStorageTierMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class GlobalStorageTierMappingLabelLengthRule:
    max_length: int

    def check(self, item: GlobalStorageTierMapping) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalStorageTierMappingCodeLengthRule:
    max_length: int

    def check(self, item: GlobalStorageTierMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalStorageTierMappingSummaryLengthRule:
    max_length: int

    def check(self, item: GlobalStorageTierMapping) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalStorageTierMappingValidator:
    """Runs every rule of a global storage tier mapping."""

    rules: list[GlobalStorageTierMappingRule]

    def validate(self, item: GlobalStorageTierMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalStorageTierMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalStorageTierMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_storage_tier_mapping_validator() -> GlobalStorageTierMappingValidator:
    return GlobalStorageTierMappingValidator(
        rules=[GlobalStorageTierMappingRequiredCodeRule(message="global storage tier mapping needs a value"), GlobalStorageTierMappingRequiredLabelRule(message="global storage tier mapping needs a value"), GlobalStorageTierMappingAllowedCodeRule(allowed=["seasonal", "lenient"]), GlobalStorageTierMappingLabelLengthRule(max_length=3600), GlobalStorageTierMappingCodeLengthRule(max_length=255), GlobalStorageTierMappingSummaryLengthRule(max_length=16)],
    )


class GlobalStorageTierMappingStore(Protocol):
    """Keeps global storage tier mappings by code."""

    def find(self, code: str) -> GlobalStorageTierMapping | None: ...

    def save(self, item: GlobalStorageTierMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalStorageTierMapping]: ...


@dataclass
class MemoryGlobalStorageTierMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalStorageTierMapping]
    order: list[str]

    def find(self, code: str) -> GlobalStorageTierMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalStorageTierMapping) -> None:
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

    def list(self) -> list[GlobalStorageTierMapping]:
        out: list[GlobalStorageTierMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_storage_tier_mapping_store() -> GlobalStorageTierMappingStore:
    return MemoryGlobalStorageTierMappingStore(items={}, order=[])


@dataclass
class CachedGlobalStorageTierMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalStorageTierMappingStore
    entries: dict[str, GlobalStorageTierMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalStorageTierMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalStorageTierMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalStorageTierMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalStorageTierMapping]:
        return self.inner.list()


def new_cached_global_storage_tier_mapping_store(
    inner: MemoryGlobalStorageTierMappingStore,
    ttl: int,
    clock: Clock,
) -> GlobalStorageTierMappingStore:
    return CachedGlobalStorageTierMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalStorageTierMappingQuery:
    """Selects global storage tier mappings. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalStorageTierMapping) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalStorageTierMapping]) -> list[GlobalStorageTierMapping]:
        matched: list[GlobalStorageTierMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_storage_tier_mappings(
    store: GlobalStorageTierMappingStore,
    query: GlobalStorageTierMappingQuery,
) -> list[GlobalStorageTierMapping]:
    return query.apply(store.list())


class GlobalStorageTierMappingStep(Protocol):
    """One step of the global storage tier mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalStorageTierMapping, value: float) -> float: ...


@dataclass
class LabelGlobalStorageTierMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: GlobalStorageTierMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredGlobalStorageTierMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalStorageTierMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalStorageTierMappingBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: GlobalStorageTierMapping, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class PercentGlobalStorageTierMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalStorageTierMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGlobalStorageTierMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalStorageTierMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalStorageTierMappingEngine:
    """Runs the global storage tier mapping steps in order and keeps a trace of each."""

    steps: list[GlobalStorageTierMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalStorageTierMapping) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[GlobalStorageTierMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_storage_tier_mapping_engine() -> GlobalStorageTierMappingEngine:
    return GlobalStorageTierMappingEngine(
        steps=[LabelGlobalStorageTierMappingAdjuster(factors={"online": 0.86}), TieredGlobalStorageTierMappingAdjuster(bounds=[1359.0, 2383.0, 6388.0], rates=[1.05, 0.95, 0.86]), GlobalStorageTierMappingBytesScannedOffsetAdjuster(weight=1.52), PercentGlobalStorageTierMappingAdjuster(percent=-12.1), CapGlobalStorageTierMappingAdjuster(cap=9918.0)],
        trace=[],
        floor=2.7,
        ceiling=34111.5,
    )


@dataclass
class GlobalStorageTierMappingView:
    """How screens and exports show a global storage tier mapping."""

    code: str
    label: str
    capacity_text: str
    bytes_scanned: str
    approved: str
    summary: str
    accuracy_text: str
    phone_text: str
    status_label: str


def to_global_storage_tier_mapping_view(item: GlobalStorageTierMapping) -> GlobalStorageTierMappingView:
    return GlobalStorageTierMappingView(
        code=item.code,
        label=truncate(item.label, 80),
        capacity_text=str(item.capacity),
        bytes_scanned=str(item.bytes_scanned),
        approved=f"{item.approved}",
        summary=truncate(item.summary, 80),
        accuracy_text=format(item.accuracy, ".2f"),
        phone_text=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_global_storage_tier_mapping_views(
    items: list[GlobalStorageTierMapping],
) -> list[GlobalStorageTierMappingView]:
    views: list[GlobalStorageTierMappingView] = []
    for item in items:
        views.append(to_global_storage_tier_mapping_view(item))
    return views


def sum_global_storage_tier_mapping_view(view: GlobalStorageTierMappingView) -> float:
    parsed_capacity = int(view.capacity_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_accuracy = float(view.accuracy_text)
    return float(parsed_capacity) + float(parsed_bytes_scanned) + parsed_accuracy


@dataclass
class GlobalStorageTierMappingReport:
    """Totals of global storage tier mappings by label."""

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


def build_global_storage_tier_mapping_report(
    title: str,
    items: list[GlobalStorageTierMapping],
    clock: Clock,
) -> GlobalStorageTierMappingReport:
    groups: dict[str, list[GlobalStorageTierMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalStorageTierMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return GlobalStorageTierMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalStorageTierMappingManager:
    """Moves global storage tier mappings through their life cycle and keeps a journal of what it did."""

    store: GlobalStorageTierMappingStore
    validator: GlobalStorageTierMappingValidator
    clock: Clock
    journal: list[str]
    engine: GlobalStorageTierMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global storage tier mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalStorageTierMappingStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global storage tier mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalStorageTierMappingStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global storage tier mapping {code} not found")
        result = self.engine.evaluate(item)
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


def new_global_storage_tier_mapping_manager(
    store: GlobalStorageTierMappingStore,
    clock: Clock,
) -> GlobalStorageTierMappingManager:
    return GlobalStorageTierMappingManager(
        store=store,
        validator=default_global_storage_tier_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_global_storage_tier_mapping_engine(),
    )


def global_storage_tier_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 14910.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 14910.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_global_storage_tier_mapping(score: float) -> str:
    """Names the band a global storage tier mapping score falls in."""
    if score < 5.9:
        return "critical"
    if score < 50.4:
        return "minimal"
    if score < 61.7:
        return "high"
    if score < 80.7:
        return "low"
    return "ok"


def global_storage_tier_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_global_storage_tier_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
