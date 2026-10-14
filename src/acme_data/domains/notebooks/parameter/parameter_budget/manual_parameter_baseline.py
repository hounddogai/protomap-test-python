"""Manual parameter baselines: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ManualParameterBaselineStatus(StrEnum):
    """Where a manual parameter baseline is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualParameterBaseline:
    """A manual parameter baseline. Its code is unique within a tenant."""

    code: str
    name: str
    retries: int
    title: str
    dataset_id: str
    status: ManualParameterBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualParameterBaselineStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualParameterBaselineStatus) -> bool:
        match self.status:
            case ManualParameterBaselineStatus.OPEN:
                match next_:
                    case ManualParameterBaselineStatus.RESOLVED:
                        return True
                return False
            case ManualParameterBaselineStatus.IN_REVIEW:
                return next_ == ManualParameterBaselineStatus.RESOLVED or next_ == ManualParameterBaselineStatus.REOPENED
            case ManualParameterBaselineStatus.RESOLVED:
                match next_:
                    case ManualParameterBaselineStatus.REOPENED | ManualParameterBaselineStatus.ARCHIVED:
                        return True
                return False
            case ManualParameterBaselineStatus.REOPENED:
                match next_:
                    case ManualParameterBaselineStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualParameterBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual parameter baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual parameter baseline'} {self.code}"

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> ManualParameterBaseline:
        return ManualParameterBaseline(
            code=self.code,
            name=self.name,
            retries=self.retries,
            title=self.title,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_parameter_baseline(code: str, name: str) -> ManualParameterBaseline:
    """Starts a manual parameter baseline in status open."""
    return ManualParameterBaseline(
        code=code,
        name=name,
        retries=0,
        title="",
        dataset_id="",
        status=ManualParameterBaselineStatus.OPEN,
    )


class ManualParameterBaselineRule(Protocol):
    """A rule a manual parameter baseline must pass. Check returns its problems, or none."""

    def check(self, item: ManualParameterBaseline) -> list[str]: ...


@dataclass
class ManualParameterBaselineCodePrefixRule:
    prefix: str

    def check(self, item: ManualParameterBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualParameterBaselineRequiredCodeRule:
    message: str

    def check(self, item: ManualParameterBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualParameterBaselineRetriesRangeRule:
    min: int
    max: int

    def check(self, item: ManualParameterBaseline) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class ManualParameterBaselineRequiredDatasetIdRule:
    message: str

    def check(self, item: ManualParameterBaseline) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualParameterBaselineValidator:
    """Runs every rule of a manual parameter baseline."""

    rules: list[ManualParameterBaselineRule]

    def validate(self, item: ManualParameterBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualParameterBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualParameterBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_parameter_baseline_validator() -> ManualParameterBaselineValidator:
    return ManualParameterBaselineValidator(
        rules=[ManualParameterBaselineCodePrefixRule(prefix="ACM"), ManualParameterBaselineRequiredCodeRule(message="manual parameter baseline needs this field"), ManualParameterBaselineRetriesRangeRule(min=120, max=255), ManualParameterBaselineRequiredDatasetIdRule(message="manual parameter baseline needs this field")],
    )


class ManualParameterBaselineStore(Protocol):
    """Keeps manual parameter baselines by code."""

    def find(self, code: str) -> ManualParameterBaseline | None: ...

    def save(self, item: ManualParameterBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualParameterBaseline]: ...


@dataclass
class MemoryManualParameterBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualParameterBaseline]
    order: list[str]

    def find(self, code: str) -> ManualParameterBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualParameterBaseline) -> None:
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

    def list(self) -> list[ManualParameterBaseline]:
        out: list[ManualParameterBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_parameter_baseline_store() -> ManualParameterBaselineStore:
    return MemoryManualParameterBaselineStore(items={}, order=[])


@dataclass
class CachedManualParameterBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualParameterBaselineStore
    entries: dict[str, ManualParameterBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualParameterBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualParameterBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualParameterBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualParameterBaseline]:
        return self.inner.list()


def new_cached_manual_parameter_baseline_store(
    inner: MemoryManualParameterBaselineStore,
    ttl: int,
    clock: Clock,
) -> ManualParameterBaselineStore:
    return CachedManualParameterBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualParameterBaselineQuery:
    """Selects manual parameter baselines. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualParameterBaseline) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualParameterBaseline]) -> list[ManualParameterBaseline]:
        matched: list[ManualParameterBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_parameter_baselines(
    store: ManualParameterBaselineStore,
    query: ManualParameterBaselineQuery,
) -> list[ManualParameterBaseline]:
    return query.apply(store.list())


class ManualParameterBaselineAdjuster(Protocol):
    """One step of the manual parameter baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualParameterBaseline, value: float) -> float: ...


@dataclass
class FlaggedManualParameterBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualParameterBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentManualParameterBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualParameterBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredManualParameterBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualParameterBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumManualParameterBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualParameterBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapManualParameterBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualParameterBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualParameterBaselineEngine:
    """Runs the manual parameter baseline steps in order and keeps a trace of each."""

    steps: list[ManualParameterBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualParameterBaseline) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ManualParameterBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_parameter_baseline_engine(flags: Registry) -> ManualParameterBaselineEngine:
    return ManualParameterBaselineEngine(
        steps=[FlaggedManualParameterBaselineAdjuster(flags=flags, flag="manual-parameter-baseline-weighted", percent=-9.7), PercentManualParameterBaselineAdjuster(percent=9.1), TieredManualParameterBaselineAdjuster(bounds=[1611.0, 5366.0], rates=[0.89, 0.91]), MinimumManualParameterBaselineAdjuster(minimum=17.9), CapManualParameterBaselineAdjuster(cap=10638.0)],
        trace=[],
        floor=1.4,
        ceiling=29716.4,
    )


@dataclass
class ManualParameterBaselineWorkflow:
    """Moves manual parameter baselines through their life cycle and keeps a journal of what it did."""

    store: ManualParameterBaselineStore
    validator: ManualParameterBaselineValidator
    clock: Clock
    journal: list[str]
    engine: ManualParameterBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual parameter baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualParameterBaselineStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual parameter baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualParameterBaselineStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual parameter baseline {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_manual_parameter_baseline_workflow(
    store: ManualParameterBaselineStore,
    clock: Clock,
    flags: Registry,
) -> ManualParameterBaselineWorkflow:
    return ManualParameterBaselineWorkflow(
        store=store,
        validator=default_manual_parameter_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_parameter_baseline_engine(flags),
    )


def normalize_manual_parameter_baseline_code(code: str) -> str:
    """Puts a manual parameter baseline code in its canonical MPB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MPB-"):
        return clean
    return f"MPB-{clean.replace(' ', '-')}"


def manual_parameter_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
