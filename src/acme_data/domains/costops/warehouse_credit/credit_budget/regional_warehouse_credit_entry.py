"""Regional warehouse credit entries: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class RegionalWarehouseCreditEntryStatus(StrEnum):
    """Where a regional warehouse credit entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalWarehouseCreditEntry:
    """The record of a regional warehouse credit entry and its current status."""

    code: str
    label: str
    timezone: str
    row_count: int
    dataset_id: str
    attributes: dict[str, str]
    window_days: int
    active: bool
    name: str
    retries: int
    status: RegionalWarehouseCreditEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalWarehouseCreditEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalWarehouseCreditEntryStatus) -> bool:
        match self.status:
            case RegionalWarehouseCreditEntryStatus.REQUESTED:
                return next_ == RegionalWarehouseCreditEntryStatus.GRANTED or next_ == RegionalWarehouseCreditEntryStatus.REVOKED
            case RegionalWarehouseCreditEntryStatus.GRANTED:
                match next_:
                    case RegionalWarehouseCreditEntryStatus.EXPIRED:
                        return True
                return False
            case RegionalWarehouseCreditEntryStatus.REVOKED:
                match next_:
                    case RegionalWarehouseCreditEntryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalWarehouseCreditEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional warehouse credit entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional warehouse credit entry'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_load(self) -> float:
        return round(float(self.row_count) - float(self.window_days), 2)

    def copy(self) -> RegionalWarehouseCreditEntry:
        return RegionalWarehouseCreditEntry(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            row_count=self.row_count,
            dataset_id=self.dataset_id,
            attributes=self.attributes,
            window_days=self.window_days,
            active=self.active,
            name=self.name,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_warehouse_credit_entry(code: str, label: str) -> RegionalWarehouseCreditEntry:
    """Starts a regional warehouse credit entry in status requested."""
    return RegionalWarehouseCreditEntry(
        code=code,
        label=label,
        timezone="",
        row_count=0,
        dataset_id="",
        attributes={},
        window_days=0,
        active=False,
        name="",
        retries=0,
        status=RegionalWarehouseCreditEntryStatus.REQUESTED,
    )


class RegionalWarehouseCreditEntryRule(Protocol):
    """A rule a regional warehouse credit entry must pass. Check returns its problems, or none."""

    def check(self, item: RegionalWarehouseCreditEntry) -> list[str]: ...


@dataclass
class RegionalWarehouseCreditEntryRequiredDatasetIdRule:
    message: str

    def check(self, item: RegionalWarehouseCreditEntry) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalWarehouseCreditEntryDatasetIdLengthRule:
    max_length: int

    def check(self, item: RegionalWarehouseCreditEntry) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalWarehouseCreditEntryLabelLengthRule:
    max_length: int

    def check(self, item: RegionalWarehouseCreditEntry) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalWarehouseCreditEntryRowCountRangeRule:
    min: int
    max: int

    def check(self, item: RegionalWarehouseCreditEntry) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class RegionalWarehouseCreditEntryRetriesRangeRule:
    min: int
    max: int

    def check(self, item: RegionalWarehouseCreditEntry) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class RegionalWarehouseCreditEntryValidator:
    """Runs every rule of a regional warehouse credit entry."""

    rules: list[RegionalWarehouseCreditEntryRule]

    def validate(self, item: RegionalWarehouseCreditEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalWarehouseCreditEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalWarehouseCreditEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_warehouse_credit_entry_validator() -> RegionalWarehouseCreditEntryValidator:
    return RegionalWarehouseCreditEntryValidator(
        rules=[RegionalWarehouseCreditEntryRequiredDatasetIdRule(message="regional warehouse credit entry needs a value"), RegionalWarehouseCreditEntryDatasetIdLengthRule(max_length=64), RegionalWarehouseCreditEntryLabelLengthRule(max_length=80), RegionalWarehouseCreditEntryRowCountRangeRule(min=80, max=1000), RegionalWarehouseCreditEntryRetriesRangeRule(min=64, max=255)],
    )


class RegionalWarehouseCreditEntryStore(Protocol):
    """Keeps regional warehouse credit entries by code."""

    def find(self, code: str) -> RegionalWarehouseCreditEntry | None: ...

    def save(self, item: RegionalWarehouseCreditEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalWarehouseCreditEntry]: ...


@dataclass
class MemoryRegionalWarehouseCreditEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalWarehouseCreditEntry]
    order: list[str]

    def find(self, code: str) -> RegionalWarehouseCreditEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalWarehouseCreditEntry) -> None:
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

    def list(self) -> list[RegionalWarehouseCreditEntry]:
        out: list[RegionalWarehouseCreditEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_warehouse_credit_entry_store() -> RegionalWarehouseCreditEntryStore:
    return MemoryRegionalWarehouseCreditEntryStore(items={}, order=[])


@dataclass
class CachedRegionalWarehouseCreditEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalWarehouseCreditEntryStore
    entries: dict[str, RegionalWarehouseCreditEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalWarehouseCreditEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalWarehouseCreditEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalWarehouseCreditEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalWarehouseCreditEntry]:
        return self.inner.list()


def new_cached_regional_warehouse_credit_entry_store(
    inner: MemoryRegionalWarehouseCreditEntryStore,
    ttl: int,
    clock: Clock,
) -> RegionalWarehouseCreditEntryStore:
    return CachedRegionalWarehouseCreditEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalWarehouseCreditEntryQuery:
    """Selects regional warehouse credit entries. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalWarehouseCreditEntry) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalWarehouseCreditEntry]) -> list[RegionalWarehouseCreditEntry]:
        matched: list[RegionalWarehouseCreditEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_warehouse_credit_entries(
    store: RegionalWarehouseCreditEntryStore,
    query: RegionalWarehouseCreditEntryQuery,
) -> list[RegionalWarehouseCreditEntry]:
    return query.apply(store.list())


class RegionalWarehouseCreditEntryFactor(Protocol):
    """One step of the regional warehouse credit entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalWarehouseCreditEntry, value: float) -> float: ...


@dataclass
class LabelRegionalWarehouseCreditEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RegionalWarehouseCreditEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRegionalWarehouseCreditEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalWarehouseCreditEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalWarehouseCreditEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalWarehouseCreditEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRegionalWarehouseCreditEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalWarehouseCreditEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRegionalWarehouseCreditEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalWarehouseCreditEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalWarehouseCreditEntryEngine:
    """Runs the regional warehouse credit entry steps in order and keeps a trace of each."""

    steps: list[RegionalWarehouseCreditEntryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalWarehouseCreditEntry) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[RegionalWarehouseCreditEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_warehouse_credit_entry_engine() -> RegionalWarehouseCreditEntryEngine:
    return RegionalWarehouseCreditEntryEngine(
        steps=[LabelRegionalWarehouseCreditEntryAdjuster(factors={"east": 1.24}), PercentRegionalWarehouseCreditEntryAdjuster(percent=-21.5), RoundingRegionalWarehouseCreditEntryAdjuster(step=0.1), MinimumRegionalWarehouseCreditEntryAdjuster(minimum=27.5), TieredRegionalWarehouseCreditEntryAdjuster(bounds=[623.0, 5859.0], rates=[1.02, 1.07])],
        trace=[],
        floor=1.5,
        ceiling=28104.0,
    )


@dataclass
class RegionalWarehouseCreditEntryView:
    """How screens and exports show a regional warehouse credit entry."""

    code_text: str
    label: str
    timezone: str
    row_count: str
    dataset_id_text: str
    window_days_text: str
    active: str
    name: str
    retries_text: str
    status_label: str


def to_regional_warehouse_credit_entry_view(item: RegionalWarehouseCreditEntry) -> RegionalWarehouseCreditEntryView:
    return RegionalWarehouseCreditEntryView(
        code_text=item.code,
        label=item.label,
        timezone=truncate(item.timezone, 120),
        row_count=str(item.row_count),
        dataset_id_text=item.dataset_id,
        window_days_text=str(item.window_days),
        active=f"{item.active}",
        name=item.name,
        retries_text=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_regional_warehouse_credit_entry_views(
    items: list[RegionalWarehouseCreditEntry],
) -> list[RegionalWarehouseCreditEntryView]:
    views: list[RegionalWarehouseCreditEntryView] = []
    for item in items:
        views.append(to_regional_warehouse_credit_entry_view(item))
    return views


def sum_regional_warehouse_credit_entry_view(view: RegionalWarehouseCreditEntryView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_window_days = int(view.window_days_text)
    parsed_retries = int(view.retries_text)
    return float(parsed_row_count) + float(parsed_window_days) + float(parsed_retries)


@dataclass
class RegionalWarehouseCreditEntryDesk:
    """Moves regional warehouse credit entries through their life cycle and keeps a journal of what it did."""

    store: RegionalWarehouseCreditEntryStore
    validator: RegionalWarehouseCreditEntryValidator
    clock: Clock
    journal: list[str]
    engine: RegionalWarehouseCreditEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional warehouse credit entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalWarehouseCreditEntryStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional warehouse credit entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalWarehouseCreditEntryStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional warehouse credit entry {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_regional_warehouse_credit_entry_desk(
    store: RegionalWarehouseCreditEntryStore,
    clock: Clock,
) -> RegionalWarehouseCreditEntryDesk:
    return RegionalWarehouseCreditEntryDesk(
        store=store,
        validator=default_regional_warehouse_credit_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_warehouse_credit_entry_engine(),
    )


def regional_warehouse_credit_entry_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def regional_warehouse_credit_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.63
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_regional_warehouse_credit_entry_code(code: str) -> str:
    """Puts a regional warehouse credit entry code in its canonical RWCE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RWCE-"):
        return clean
    return f"RWCE-{clean.replace(' ', '-')}"


def classify_regional_warehouse_credit_entry(score: float) -> str:
    """Names the band a regional warehouse credit entry score falls in."""
    if score < 11.1:
        return "watch"
    if score < 14.8:
        return "elevated"
    return "ok"
