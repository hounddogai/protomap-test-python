"""Manual parameter targets: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.export_cycle.pending_export_cycle import pending_export_cycle_bucket
from acme_data.domains.notebooks.export_item.export_cycle.strict_export_notice import StrictExportNotice
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ManualParameterTargetStatus(StrEnum):
    """Where a manual parameter target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualParameterTarget:
    """One manual parameter target, with what the planners need to act on it."""

    code: str
    label: str
    column: str
    budget: float
    minimum: float
    category: str
    version: int
    checksum: str
    status: ManualParameterTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualParameterTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualParameterTargetStatus) -> bool:
        match self.status:
            case ManualParameterTargetStatus.NEW:
                match next_:
                    case ManualParameterTargetStatus.FAILED:
                        return True
                return False
            case ManualParameterTargetStatus.QUEUED:
                match next_:
                    case ManualParameterTargetStatus.RUNNING:
                        return True
                return False
            case ManualParameterTargetStatus.RUNNING:
                match next_:
                    case ManualParameterTargetStatus.DONE:
                        return True
                return False
            case ManualParameterTargetStatus.DONE:
                return next_ == ManualParameterTargetStatus.FAILED
        return False

    def move_to(self, next_: ManualParameterTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual parameter target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'manual parameter target'} {self.code}"

    def effective_load(self) -> float:
        return round(self.budget - float(self.version), 2)

    def copy(self) -> ManualParameterTarget:
        return ManualParameterTarget(
            code=self.code,
            label=self.label,
            column=self.column,
            budget=self.budget,
            minimum=self.minimum,
            category=self.category,
            version=self.version,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_manual_parameter_target(code: str, label: str) -> ManualParameterTarget:
    """Starts a manual parameter target in status new."""
    return ManualParameterTarget(
        code=code,
        label=label,
        column="",
        budget=0.0,
        minimum=0.0,
        category="",
        version=0,
        checksum="",
        status=ManualParameterTargetStatus.NEW,
    )


class ManualParameterTargetRule(Protocol):
    """A rule a manual parameter target must pass. Check returns its problems, or none."""

    def check(self, item: ManualParameterTarget) -> list[str]: ...


@dataclass
class ManualParameterTargetCodePrefixRule:
    prefix: str

    def check(self, item: ManualParameterTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualParameterTargetMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ManualParameterTarget) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class ManualParameterTargetRequiredColumnRule:
    message: str

    def check(self, item: ManualParameterTarget) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualParameterTargetRequiredLabelRule:
    message: str

    def check(self, item: ManualParameterTarget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualParameterTargetValidator:
    """Runs every rule of a manual parameter target."""

    rules: list[ManualParameterTargetRule]

    def validate(self, item: ManualParameterTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualParameterTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualParameterTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_parameter_target_validator() -> ManualParameterTargetValidator:
    return ManualParameterTargetValidator(
        rules=[ManualParameterTargetCodePrefixRule(prefix="ACM"), ManualParameterTargetMinimumRangeRule(min=5.6, max=3424.8), ManualParameterTargetRequiredColumnRule(message="manual parameter target needs a value"), ManualParameterTargetRequiredLabelRule(message="manual parameter target needs this field")],
    )


class ManualParameterTargetStore(Protocol):
    """Keeps manual parameter targets by code."""

    def find(self, code: str) -> ManualParameterTarget | None: ...

    def save(self, item: ManualParameterTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualParameterTarget]: ...


@dataclass
class MemoryManualParameterTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualParameterTarget]
    order: list[str]

    def find(self, code: str) -> ManualParameterTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualParameterTarget) -> None:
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

    def list(self) -> list[ManualParameterTarget]:
        out: list[ManualParameterTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_parameter_target_store() -> ManualParameterTargetStore:
    return MemoryManualParameterTargetStore(items={}, order=[])


@dataclass
class CachedManualParameterTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualParameterTargetStore
    entries: dict[str, ManualParameterTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualParameterTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualParameterTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualParameterTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualParameterTarget]:
        return self.inner.list()


def new_cached_manual_parameter_target_store(
    inner: MemoryManualParameterTargetStore,
    ttl: int,
    clock: Clock,
) -> ManualParameterTargetStore:
    return CachedManualParameterTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualParameterTargetQuery:
    """Selects manual parameter targets. Empty fields match all."""

    category: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualParameterTarget) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualParameterTarget]) -> list[ManualParameterTarget]:
        matched: list[ManualParameterTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_parameter_targets(
    store: ManualParameterTargetStore,
    query: ManualParameterTargetQuery,
) -> list[ManualParameterTarget]:
    return query.apply(store.list())


class ManualParameterTargetFactor(Protocol):
    """One step of the manual parameter target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualParameterTarget, value: float) -> float: ...


@dataclass
class MinimumManualParameterTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualParameterTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapManualParameterTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualParameterTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualParameterTargetVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: ManualParameterTarget, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class TieredManualParameterTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualParameterTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualParameterTargetEngine:
    """Runs the manual parameter target steps in order and keeps a trace of each."""

    steps: list[ManualParameterTargetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualParameterTarget) -> float:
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

    def evaluate_all(self, items: list[ManualParameterTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_parameter_target_engine() -> ManualParameterTargetEngine:
    return ManualParameterTargetEngine(
        steps=[MinimumManualParameterTargetAdjuster(minimum=14.9), CapManualParameterTargetAdjuster(cap=17009.0), ManualParameterTargetVersionOffsetAdjuster(weight=0.87), TieredManualParameterTargetAdjuster(bounds=[2082.0, 3633.0, 9086.0], rates=[1.18, 1.16, 1.08])],
        trace=[],
        floor=1.4,
        ceiling=21818.1,
    )


@dataclass
class ManualParameterTargetView:
    """How screens and exports show a manual parameter target."""

    code_text: str
    label: str
    column: str
    budget: str
    minimum: str
    category: str
    version: str
    checksum: str
    status_label: str


def to_manual_parameter_target_view(item: ManualParameterTarget) -> ManualParameterTargetView:
    return ManualParameterTargetView(
        code_text=item.code,
        label=item.label,
        column=item.column,
        budget=format(item.budget, ".2f"),
        minimum=format(item.minimum, ".2f"),
        category=item.category,
        version=str(item.version),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_manual_parameter_target_views(items: list[ManualParameterTarget]) -> list[ManualParameterTargetView]:
    views: list[ManualParameterTargetView] = []
    for item in items:
        views.append(to_manual_parameter_target_view(item))
    return views


def sum_manual_parameter_target_view(view: ManualParameterTargetView) -> float:
    parsed_budget = float(view.budget)
    parsed_minimum = float(view.minimum)
    parsed_version = int(view.version)
    return parsed_budget + parsed_minimum + float(parsed_version)


@dataclass
class ManualParameterTargetManager:
    """Moves manual parameter targets through their life cycle and keeps a journal of what it did."""

    store: ManualParameterTargetStore
    validator: ManualParameterTargetValidator
    clock: Clock
    journal: list[str]
    engine: ManualParameterTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual parameter target {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualParameterTargetStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual parameter target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualParameterTargetStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual parameter target {code} not found")
        result = self.engine.price(item)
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


def new_manual_parameter_target_manager(
    store: ManualParameterTargetStore,
    clock: Clock,
) -> ManualParameterTargetManager:
    return ManualParameterTargetManager(
        store=store,
        validator=default_manual_parameter_target_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_parameter_target_engine(),
    )


def manual_parameter_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_manual_parameter_target_code(code: str) -> str:
    """Puts a manual parameter target code in its canonical MPT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MPT-"):
        return clean
    return f"MPT-{clean.replace(' ', '-')}"


def merge_manual_parameter_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_strict_export_notices_for_target(items: list[StrictExportNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_manual_parameter_targets_from_notice(items: list[StrictExportNotice]) -> list[ManualParameterTarget]:
    out: list[ManualParameterTarget] = []
    for item in items:
        derived = new_manual_parameter_target(item.code + "-copy", item.label())
        out.append(derived)
    return out


def assign_manual_parameter_target(item: ManualParameterTarget) -> str:
    return pending_export_cycle_bucket(item.effective_load())
