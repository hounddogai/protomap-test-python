"""Scheduled snapshot mappings: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.variance.scheduled_notebook_request import (
    normalize_scheduled_notebook_request_code,
)
from acme_data.domains.notebooks.notebook.variance.seasonal_notebook_variance import SeasonalNotebookVariance
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledSnapshotMappingStatus(StrEnum):
    """Where a scheduled snapshot mapping is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledSnapshotMapping:
    """A scheduled snapshot mapping. Its code is unique within a tenant."""

    code: str
    label: str
    ceiling: float
    quantity: int
    minimum: float
    bytes_scanned: int
    external_ref: str
    archived: bool
    status: ScheduledSnapshotMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledSnapshotMappingStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledSnapshotMappingStatus) -> bool:
        match self.status:
            case ScheduledSnapshotMappingStatus.REQUESTED:
                return next_ == ScheduledSnapshotMappingStatus.GRANTED or next_ == ScheduledSnapshotMappingStatus.EXPIRED
            case ScheduledSnapshotMappingStatus.GRANTED:
                match next_:
                    case ScheduledSnapshotMappingStatus.REVOKED:
                        return True
                return False
            case ScheduledSnapshotMappingStatus.REVOKED:
                return next_ == ScheduledSnapshotMappingStatus.EXPIRED
        return False

    def move_to(self, next_: ScheduledSnapshotMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled snapshot mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_exposure(self) -> float:
        return round(float(self.bytes_scanned) + self.minimum, 2)

    def copy(self) -> ScheduledSnapshotMapping:
        return ScheduledSnapshotMapping(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            quantity=self.quantity,
            minimum=self.minimum,
            bytes_scanned=self.bytes_scanned,
            external_ref=self.external_ref,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_snapshot_mapping(code: str, label: str) -> ScheduledSnapshotMapping:
    """Starts a scheduled snapshot mapping in status requested."""
    return ScheduledSnapshotMapping(
        code=code,
        label=label,
        ceiling=0.0,
        quantity=0,
        minimum=0.0,
        bytes_scanned=0,
        external_ref="",
        archived=False,
        status=ScheduledSnapshotMappingStatus.REQUESTED,
    )


class ScheduledSnapshotMappingRule(Protocol):
    """A rule a scheduled snapshot mapping must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledSnapshotMapping) -> list[str]: ...


@dataclass
class ScheduledSnapshotMappingRequiredCodeRule:
    message: str

    def check(self, item: ScheduledSnapshotMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledSnapshotMappingArchivedGuardRule:
    limit: float

    def check(self, item: ScheduledSnapshotMapping) -> list[str]:
        if item.archived and item.ceiling > self.limit:
            return [f"ceiling {item.ceiling} exceeds {self.limit} while archived"]
        return []


@dataclass
class ScheduledSnapshotMappingBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledSnapshotMapping) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledSnapshotMappingAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: ScheduledSnapshotMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is below minimum"]
        return []


@dataclass
class ScheduledSnapshotMappingCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledSnapshotMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledSnapshotMappingValidator:
    """Runs every rule of a scheduled snapshot mapping."""

    rules: list[ScheduledSnapshotMappingRule]

    def validate(self, item: ScheduledSnapshotMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledSnapshotMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledSnapshotMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_snapshot_mapping_validator() -> ScheduledSnapshotMappingValidator:
    return ScheduledSnapshotMappingValidator(
        rules=[ScheduledSnapshotMappingRequiredCodeRule(message="scheduled snapshot mapping needs this field"), ScheduledSnapshotMappingArchivedGuardRule(limit=4.0), ScheduledSnapshotMappingBytesScannedRangeRule(min=120, max=120), ScheduledSnapshotMappingAllowedExternalRefRule(allowed=["lenient", "global"]), ScheduledSnapshotMappingCodePrefixRule(prefix="ACM")],
    )


class ScheduledSnapshotMappingStore(Protocol):
    """Keeps scheduled snapshot mappings by code."""

    def find(self, code: str) -> ScheduledSnapshotMapping | None: ...

    def save(self, item: ScheduledSnapshotMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledSnapshotMapping]: ...


@dataclass
class MemoryScheduledSnapshotMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledSnapshotMapping]
    order: list[str]

    def find(self, code: str) -> ScheduledSnapshotMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledSnapshotMapping) -> None:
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

    def list(self) -> list[ScheduledSnapshotMapping]:
        out: list[ScheduledSnapshotMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_snapshot_mapping_store() -> ScheduledSnapshotMappingStore:
    return MemoryScheduledSnapshotMappingStore(items={}, order=[])


@dataclass
class CachedScheduledSnapshotMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledSnapshotMappingStore
    entries: dict[str, ScheduledSnapshotMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledSnapshotMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledSnapshotMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledSnapshotMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledSnapshotMapping]:
        return self.inner.list()


def new_cached_scheduled_snapshot_mapping_store(
    inner: MemoryScheduledSnapshotMappingStore,
    ttl: int,
    clock: Clock,
) -> ScheduledSnapshotMappingStore:
    return CachedScheduledSnapshotMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledSnapshotMappingQuery:
    """Selects scheduled snapshot mappings. Empty fields match all."""

    label: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledSnapshotMapping) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledSnapshotMapping]) -> list[ScheduledSnapshotMapping]:
        matched: list[ScheduledSnapshotMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_snapshot_mappings(
    store: ScheduledSnapshotMappingStore,
    query: ScheduledSnapshotMappingQuery,
) -> list[ScheduledSnapshotMapping]:
    return query.apply(store.list())


class ScheduledSnapshotMappingStep(Protocol):
    """One step of the scheduled snapshot mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledSnapshotMapping, value: float) -> float: ...


@dataclass
class PercentScheduledSnapshotMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledSnapshotMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduledSnapshotMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledSnapshotMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledSnapshotMappingBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: ScheduledSnapshotMapping, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class MinimumScheduledSnapshotMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledSnapshotMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelScheduledSnapshotMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ScheduledSnapshotMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledSnapshotMappingEngine:
    """Runs the scheduled snapshot mapping steps in order and keeps a trace of each."""

    steps: list[ScheduledSnapshotMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledSnapshotMapping) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledSnapshotMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_snapshot_mapping_engine() -> ScheduledSnapshotMappingEngine:
    return ScheduledSnapshotMappingEngine(
        steps=[PercentScheduledSnapshotMappingAdjuster(percent=-18.4), TieredScheduledSnapshotMappingAdjuster(bounds=[6650.0, 7380.0], rates=[1.13, 1.08]), ScheduledSnapshotMappingBytesScannedOffsetAdjuster(weight=0.25), MinimumScheduledSnapshotMappingAdjuster(minimum=37.4), LabelScheduledSnapshotMappingAdjuster(factors={"central": 1.1, "south": 1.4, "north": 1.0})],
        trace=[],
        floor=3.3,
        ceiling=38459.0,
    )


@dataclass
class ScheduledSnapshotMappingReport:
    """Totals of scheduled snapshot mappings by label."""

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


def build_scheduled_snapshot_mapping_report(
    title: str,
    items: list[ScheduledSnapshotMapping],
    clock: Clock,
) -> ScheduledSnapshotMappingReport:
    groups: dict[str, list[ScheduledSnapshotMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledSnapshotMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return ScheduledSnapshotMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledSnapshotMappingDesk:
    """Moves scheduled snapshot mappings through their life cycle and keeps a journal of what it did."""

    store: ScheduledSnapshotMappingStore
    validator: ScheduledSnapshotMappingValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledSnapshotMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled snapshot mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledSnapshotMappingStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled snapshot mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledSnapshotMappingStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled snapshot mapping {code} not found")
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


def new_scheduled_snapshot_mapping_desk(
    store: ScheduledSnapshotMappingStore,
    clock: Clock,
) -> ScheduledSnapshotMappingDesk:
    return ScheduledSnapshotMappingDesk(
        store=store,
        validator=default_scheduled_snapshot_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_snapshot_mapping_engine(),
    )


def merge_scheduled_snapshot_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_snapshot_mapping_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def scheduled_snapshot_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 79803.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 79803.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_seasonal_notebook_variances_for_mapping(items: list[SeasonalNotebookVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_scheduled_snapshot_mappings_from_variance(
    items: list[SeasonalNotebookVariance],
) -> list[ScheduledSnapshotMapping]:
    out: list[ScheduledSnapshotMapping] = []
    for item in items:
        derived = new_scheduled_snapshot_mapping(item.code + "-plan", item.label())
        out.append(derived)
    return out


def rank_scheduled_snapshot_mapping(item: ScheduledSnapshotMapping) -> str:
    return normalize_scheduled_notebook_request_code(item.code)
