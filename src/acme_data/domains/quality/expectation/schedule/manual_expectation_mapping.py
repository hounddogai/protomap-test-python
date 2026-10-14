"""Manual expectation mappings: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualExpectationMappingStatus(StrEnum):
    """Where a manual expectation mapping is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ManualExpectationMapping:
    """One manual expectation mapping, with what the planners need to act on it."""

    code: str
    name: str
    category: str
    checksum: str
    pinned: bool
    quantity: int
    status: ManualExpectationMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualExpectationMappingStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ManualExpectationMappingStatus) -> bool:
        match self.status:
            case ManualExpectationMappingStatus.CREATED:
                return next_ == ManualExpectationMappingStatus.VALIDATED
            case ManualExpectationMappingStatus.VALIDATED:
                return next_ == ManualExpectationMappingStatus.PUBLISHED
            case ManualExpectationMappingStatus.PUBLISHED:
                return next_ == ManualExpectationMappingStatus.RETIRED
        return False

    def move_to(self, next_: ManualExpectationMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual expectation mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> ManualExpectationMapping:
        return ManualExpectationMapping(
            code=self.code,
            name=self.name,
            category=self.category,
            checksum=self.checksum,
            pinned=self.pinned,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_manual_expectation_mapping(code: str, name: str) -> ManualExpectationMapping:
    """Starts a manual expectation mapping in status created."""
    return ManualExpectationMapping(
        code=code,
        name=name,
        category="",
        checksum="",
        pinned=False,
        quantity=0,
        status=ManualExpectationMappingStatus.CREATED,
    )


class ManualExpectationMappingRule(Protocol):
    """A rule a manual expectation mapping must pass. Check returns its problems, or none."""

    def check(self, item: ManualExpectationMapping) -> list[str]: ...


@dataclass
class ManualExpectationMappingCodeLengthRule:
    max_length: int

    def check(self, item: ManualExpectationMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualExpectationMappingCategoryLengthRule:
    max_length: int

    def check(self, item: ManualExpectationMapping) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualExpectationMappingChecksumLengthRule:
    max_length: int

    def check(self, item: ManualExpectationMapping) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualExpectationMappingRequiredChecksumRule:
    message: str

    def check(self, item: ManualExpectationMapping) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualExpectationMappingRequiredNameRule:
    message: str

    def check(self, item: ManualExpectationMapping) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualExpectationMappingValidator:
    """Runs every rule of a manual expectation mapping."""

    rules: list[ManualExpectationMappingRule]

    def validate(self, item: ManualExpectationMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualExpectationMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualExpectationMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_expectation_mapping_validator() -> ManualExpectationMappingValidator:
    return ManualExpectationMappingValidator(
        rules=[ManualExpectationMappingCodeLengthRule(max_length=3600), ManualExpectationMappingCategoryLengthRule(max_length=3600), ManualExpectationMappingChecksumLengthRule(max_length=1000), ManualExpectationMappingRequiredChecksumRule(message="manual expectation mapping needs an entry"), ManualExpectationMappingRequiredNameRule(message="manual expectation mapping needs an entry")],
    )


class ManualExpectationMappingStore(Protocol):
    """Keeps manual expectation mappings by code."""

    def find(self, code: str) -> ManualExpectationMapping | None: ...

    def save(self, item: ManualExpectationMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualExpectationMapping]: ...


@dataclass
class MemoryManualExpectationMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualExpectationMapping]
    order: list[str]

    def find(self, code: str) -> ManualExpectationMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualExpectationMapping) -> None:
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

    def list(self) -> list[ManualExpectationMapping]:
        out: list[ManualExpectationMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_expectation_mapping_store() -> ManualExpectationMappingStore:
    return MemoryManualExpectationMappingStore(items={}, order=[])


@dataclass
class CachedManualExpectationMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualExpectationMappingStore
    entries: dict[str, ManualExpectationMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualExpectationMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualExpectationMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualExpectationMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualExpectationMapping]:
        return self.inner.list()


def new_cached_manual_expectation_mapping_store(
    inner: MemoryManualExpectationMappingStore,
    ttl: int,
    clock: Clock,
) -> ManualExpectationMappingStore:
    return CachedManualExpectationMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualExpectationMappingQuery:
    """Selects manual expectation mappings. Empty fields match all."""

    category: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualExpectationMapping) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualExpectationMapping]) -> list[ManualExpectationMapping]:
        matched: list[ManualExpectationMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_expectation_mappings(
    store: ManualExpectationMappingStore,
    query: ManualExpectationMappingQuery,
) -> list[ManualExpectationMapping]:
    return query.apply(store.list())


class ManualExpectationMappingAdjuster(Protocol):
    """One step of the manual expectation mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualExpectationMapping, value: float) -> float: ...


@dataclass
class CapManualExpectationMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualExpectationMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingManualExpectationMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualExpectationMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentManualExpectationMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualExpectationMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedManualExpectationMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualExpectationMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualExpectationMappingEngine:
    """Runs the manual expectation mapping steps in order and keeps a trace of each."""

    steps: list[ManualExpectationMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualExpectationMapping) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualExpectationMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_expectation_mapping_engine(flags: Registry) -> ManualExpectationMappingEngine:
    return ManualExpectationMappingEngine(
        steps=[CapManualExpectationMappingAdjuster(cap=43076.0), RoundingManualExpectationMappingAdjuster(step=0.05), PercentManualExpectationMappingAdjuster(percent=19.6), FlaggedManualExpectationMappingAdjuster(flags=flags, flag="manual-expectation-mapping-tiered", percent=-7.4)],
        trace=[],
        floor=4.3,
        ceiling=24794.8,
    )


@dataclass
class ManualExpectationMappingReport:
    """Totals of manual expectation mappings by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_manual_expectation_mapping_report(
    title: str,
    items: list[ManualExpectationMapping],
    clock: Clock,
) -> ManualExpectationMappingReport:
    groups: dict[str, list[ManualExpectationMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualExpectationMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ManualExpectationMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualExpectationMappingWorkflow:
    """Moves manual expectation mappings through their life cycle and keeps a journal of what it did."""

    store: ManualExpectationMappingStore
    validator: ManualExpectationMappingValidator
    clock: Clock
    journal: list[str]
    engine: ManualExpectationMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual expectation mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualExpectationMappingStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual expectation mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualExpectationMappingStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual expectation mapping {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_manual_expectation_mapping_workflow(
    store: ManualExpectationMappingStore,
    clock: Clock,
    flags: Registry,
) -> ManualExpectationMappingWorkflow:
    return ManualExpectationMappingWorkflow(
        store=store,
        validator=default_manual_expectation_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_expectation_mapping_engine(flags),
    )


def normalize_manual_expectation_mapping_code(code: str) -> str:
    """Puts a manual expectation mapping code in its canonical MEM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MEM-"):
        return clean
    return f"MEM-{clean.replace(' ', '-')}"


def manual_expectation_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_expectation_mapping_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
