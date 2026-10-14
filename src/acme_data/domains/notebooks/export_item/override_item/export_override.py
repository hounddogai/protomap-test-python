"""Export overrides: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.batch.manual_notebook_audit import manual_notebook_audit_bucket
from acme_data.domains.notebooks.notebook.batch.rolling_notebook_window import RollingNotebookWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class ExportOverrideStatus(StrEnum):
    """Where a export override is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ExportOverride:
    """A export override. Its code is unique within a tenant."""

    code: str
    title: str
    channel: str
    currency: str
    attributes: dict[str, str]
    dataset_id: str
    grace_days: int
    capacity: int
    status: ExportOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportOverrideStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ExportOverrideStatus) -> bool:
        match self.status:
            case ExportOverrideStatus.DRAFT:
                return next_ == ExportOverrideStatus.CLOSED
            case ExportOverrideStatus.PENDING:
                match next_:
                    case ExportOverrideStatus.SUSPENDED:
                        return True
                return False
            case ExportOverrideStatus.ACTIVE:
                match next_:
                    case ExportOverrideStatus.SUSPENDED:
                        return True
                return False
            case ExportOverrideStatus.SUSPENDED:
                return next_ == ExportOverrideStatus.CLOSED
        return False

    def move_to(self, next_: ExportOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'export override'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_exposure(self) -> float:
        return round(float(self.grace_days) * float(self.capacity), 2)

    def copy(self) -> ExportOverride:
        return ExportOverride(
            code=self.code,
            title=self.title,
            channel=self.channel,
            currency=self.currency,
            attributes=self.attributes,
            dataset_id=self.dataset_id,
            grace_days=self.grace_days,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_export_override(code: str, title: str) -> ExportOverride:
    """Starts a export override in status draft."""
    return ExportOverride(
        code=code,
        title=title,
        channel="",
        currency="",
        attributes={},
        dataset_id="",
        grace_days=0,
        capacity=0,
        status=ExportOverrideStatus.DRAFT,
    )


class ExportOverrideRule(Protocol):
    """A rule a export override must pass. Check returns its problems, or none."""

    def check(self, item: ExportOverride) -> list[str]: ...


@dataclass
class ExportOverrideGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ExportOverride) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class ExportOverrideRequiredCodeRule:
    message: str

    def check(self, item: ExportOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportOverrideAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ExportOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class ExportOverrideChannelLengthRule:
    max_length: int

    def check(self, item: ExportOverride) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportOverrideValidator:
    """Runs every rule of a export override."""

    rules: list[ExportOverrideRule]

    def validate(self, item: ExportOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExportOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_override_validator() -> ExportOverrideValidator:
    return ExportOverrideValidator(
        rules=[ExportOverrideGraceDaysRangeRule(min=32, max=1000), ExportOverrideRequiredCodeRule(message="export override needs an entry"), ExportOverrideAllowedCodeRule(allowed=["regional", "pending"]), ExportOverrideChannelLengthRule(max_length=120)],
    )


class ExportOverrideStore(Protocol):
    """Keeps export overrides by code."""

    def find(self, code: str) -> ExportOverride | None: ...

    def save(self, item: ExportOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportOverride]: ...


@dataclass
class MemoryExportOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportOverride]
    order: list[str]

    def find(self, code: str) -> ExportOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportOverride) -> None:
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

    def list(self) -> list[ExportOverride]:
        out: list[ExportOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_override_store() -> ExportOverrideStore:
    return MemoryExportOverrideStore(items={}, order=[])


@dataclass
class CachedExportOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportOverrideStore
    entries: dict[str, ExportOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportOverride]:
        return self.inner.list()


def new_cached_export_override_store(
    inner: MemoryExportOverrideStore,
    ttl: int,
    clock: Clock,
) -> ExportOverrideStore:
    return CachedExportOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportOverrideQuery:
    """Selects export overrides. Empty fields match all."""

    channel: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExportOverride) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportOverride]) -> list[ExportOverride]:
        matched: list[ExportOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_overrides(store: ExportOverrideStore, query: ExportOverrideQuery) -> list[ExportOverride]:
    return query.apply(store.list())


class ExportOverrideStep(Protocol):
    """One step of the export override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportOverride, value: float) -> float: ...


@dataclass
class TieredExportOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExportOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapExportOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExportOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentExportOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExportOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExportOverrideEngine:
    """Runs the export override steps in order and keeps a trace of each."""

    steps: list[ExportOverrideStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExportOverride) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[ExportOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_export_override_engine() -> ExportOverrideEngine:
    return ExportOverrideEngine(
        steps=[TieredExportOverrideAdjuster(bounds=[930.0, 2793.0, 2951.0, 6650.0], rates=[1.01, 1.18, 0.89, 0.96]), CapExportOverrideAdjuster(cap=35223.0), PercentExportOverrideAdjuster(percent=-13.1)],
        trace=[],
        floor=4.2,
        ceiling=77376.8,
    )


@dataclass
class ExportOverrideView:
    """How screens and exports show a export override."""

    code: str
    title_text: str
    channel: str
    currency: str
    dataset_id_text: str
    grace_days: str
    capacity: str
    status_label: str


def to_export_override_view(item: ExportOverride) -> ExportOverrideView:
    return ExportOverrideView(
        code=truncate(item.code, 120),
        title_text=item.title,
        channel=truncate(item.channel, 64),
        currency=truncate(item.currency, 120),
        dataset_id_text=truncate(item.dataset_id, 64),
        grace_days=str(item.grace_days),
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_export_override_views(items: list[ExportOverride]) -> list[ExportOverrideView]:
    views: list[ExportOverrideView] = []
    for item in items:
        views.append(to_export_override_view(item))
    return views


def sum_export_override_view(view: ExportOverrideView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_capacity = int(view.capacity)
    return float(parsed_grace_days) + float(parsed_capacity)


@dataclass
class ExportOverrideDesk:
    """Moves export overrides through their life cycle and keeps a journal of what it did."""

    store: ExportOverrideStore
    validator: ExportOverrideValidator
    clock: Clock
    journal: list[str]
    engine: ExportOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export override {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportOverrideStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportOverrideStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export override {code} not found")
        result = self.engine.compute(item)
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


def new_export_override_desk(store: ExportOverrideStore, clock: Clock) -> ExportOverrideDesk:
    return ExportOverrideDesk(
        store=store,
        validator=default_export_override_validator(),
        clock=clock,
        journal=[],
        engine=default_export_override_engine(),
    )


def export_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.12
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def export_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def normalize_export_override_code(code: str) -> str:
    """Puts a export override code in its canonical EO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EO-"):
        return clean
    return f"EO-{clean.replace(' ', '-')}"


def merge_export_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_rolling_notebook_windows_for_override(items: list[RollingNotebookWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_export_overrides_from_window(items: list[RollingNotebookWindow]) -> list[ExportOverride]:
    out: list[ExportOverride] = []
    for item in items:
        derived = new_export_override(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def match_export_override(item: ExportOverride) -> str:
    return manual_notebook_audit_bucket(item.weighted_exposure())
