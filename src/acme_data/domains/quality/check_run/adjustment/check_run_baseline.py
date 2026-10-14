"""Check run baselines: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.metric.incident_baseline import classify_incident_baseline
from acme_data.domains.quality.incident.metric.manual_incident_metric import ManualIncidentMetric
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class CheckRunBaselineStatus(StrEnum):
    """Where a check run baseline is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CheckRunBaseline:
    """A check run baseline. Its code is unique within a tenant."""

    code: str
    title: str
    schema_version: int
    floor_value: float
    budget: float
    minimum: float
    status: CheckRunBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunBaselineStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CheckRunBaselineStatus) -> bool:
        match self.status:
            case CheckRunBaselineStatus.REQUESTED:
                return next_ == CheckRunBaselineStatus.GRANTED or next_ == CheckRunBaselineStatus.REVOKED
            case CheckRunBaselineStatus.GRANTED:
                match next_:
                    case CheckRunBaselineStatus.EXPIRED:
                        return True
                return False
            case CheckRunBaselineStatus.REVOKED:
                return next_ == CheckRunBaselineStatus.EXPIRED
        return False

    def move_to(self, next_: CheckRunBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_total(self) -> float:
        return round(self.budget * self.minimum, 2)

    def copy(self) -> CheckRunBaseline:
        return CheckRunBaseline(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            floor_value=self.floor_value,
            budget=self.budget,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_check_run_baseline(code: str, title: str) -> CheckRunBaseline:
    """Starts a check run baseline in status requested."""
    return CheckRunBaseline(
        code=code,
        title=title,
        schema_version=0,
        floor_value=0.0,
        budget=0.0,
        minimum=0.0,
        status=CheckRunBaselineStatus.REQUESTED,
    )


class CheckRunBaselineRule(Protocol):
    """A rule a check run baseline must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunBaseline) -> list[str]: ...


@dataclass
class CheckRunBaselineCodePrefixRule:
    prefix: str

    def check(self, item: CheckRunBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CheckRunBaselineRequiredTitleRule:
    message: str

    def check(self, item: CheckRunBaseline) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunBaselineRequiredCodeRule:
    message: str

    def check(self, item: CheckRunBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunBaselineAllowedTitleRule:
    allowed: list[str]

    def check(self, item: CheckRunBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is unknown"]
        return []


@dataclass
class CheckRunBaselineBudgetRangeRule:
    min: float
    max: float

    def check(self, item: CheckRunBaseline) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class CheckRunBaselineValidator:
    """Runs every rule of a check run baseline."""

    rules: list[CheckRunBaselineRule]

    def validate(self, item: CheckRunBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CheckRunBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_baseline_validator() -> CheckRunBaselineValidator:
    return CheckRunBaselineValidator(
        rules=[CheckRunBaselineCodePrefixRule(prefix="Q"), CheckRunBaselineRequiredTitleRule(message="check run baseline needs an entry"), CheckRunBaselineRequiredCodeRule(message="check run baseline needs a value"), CheckRunBaselineAllowedTitleRule(allowed=[]), CheckRunBaselineBudgetRangeRule(min=1.9, max=3478.7)],
    )


class CheckRunBaselineStore(Protocol):
    """Keeps check run baselines by code."""

    def find(self, code: str) -> CheckRunBaseline | None: ...

    def save(self, item: CheckRunBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunBaseline]: ...


@dataclass
class MemoryCheckRunBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunBaseline]
    order: list[str]

    def find(self, code: str) -> CheckRunBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunBaseline) -> None:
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

    def list(self) -> list[CheckRunBaseline]:
        out: list[CheckRunBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_baseline_store() -> CheckRunBaselineStore:
    return MemoryCheckRunBaselineStore(items={}, order=[])


@dataclass
class CachedCheckRunBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunBaselineStore
    entries: dict[str, CheckRunBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunBaseline]:
        return self.inner.list()


def new_cached_check_run_baseline_store(
    inner: MemoryCheckRunBaselineStore,
    ttl: int,
    clock: Clock,
) -> CheckRunBaselineStore:
    return CachedCheckRunBaselineStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunBaselineQuery:
    """Selects check run baselines. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunBaseline) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunBaseline]) -> list[CheckRunBaseline]:
        matched: list[CheckRunBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_baselines(store: CheckRunBaselineStore, query: CheckRunBaselineQuery) -> list[CheckRunBaseline]:
    return query.apply(store.list())


class CheckRunBaselineAdjuster(Protocol):
    """One step of the check run baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunBaseline, value: float) -> float: ...


@dataclass
class TitleCheckRunBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CheckRunBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CheckRunBaselineBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: CheckRunBaseline, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class MinimumCheckRunBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CheckRunBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentCheckRunBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CheckRunBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCheckRunBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CheckRunBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CheckRunBaselineEngine:
    """Runs the check run baseline steps in order and keeps a trace of each."""

    steps: list[CheckRunBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CheckRunBaseline) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CheckRunBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_check_run_baseline_engine() -> CheckRunBaselineEngine:
    return CheckRunBaselineEngine(
        steps=[TitleCheckRunBaselineAdjuster(factors={"south": 0.94}), CheckRunBaselineBudgetOffsetAdjuster(weight=0.2), MinimumCheckRunBaselineAdjuster(minimum=31.2), PercentCheckRunBaselineAdjuster(percent=-9.1), CapCheckRunBaselineAdjuster(cap=12651.0)],
        trace=[],
        floor=0.2,
        ceiling=11585.4,
    )


@dataclass
class CheckRunBaselineManager:
    """Moves check run baselines through their life cycle and keeps a journal of what it did."""

    store: CheckRunBaselineStore
    validator: CheckRunBaselineValidator
    clock: Clock
    journal: list[str]
    engine: CheckRunBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(CheckRunBaselineStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CheckRunBaselineStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run baseline {code} not found")
        result = self.engine.evaluate(item)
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


def new_check_run_baseline_manager(store: CheckRunBaselineStore, clock: Clock) -> CheckRunBaselineManager:
    return CheckRunBaselineManager(
        store=store,
        validator=default_check_run_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_check_run_baseline_engine(),
    )


def check_run_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16173.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16173.0:
            break
        spent += amount
        accepted += 1
    return accepted


def check_run_baseline_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_check_run_baseline_code(code: str) -> str:
    """Puts a check run baseline code in its canonical CRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRB-"):
        return clean
    return f"CRB-{clean.replace(' ', '-')}"


def check_run_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_manual_incident_metrics_for_baseline(items: list[ManualIncidentMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_check_run_baselines_from_metric(items: list[ManualIncidentMetric]) -> list[CheckRunBaseline]:
    out: list[CheckRunBaseline] = []
    for item in items:
        derived = new_check_run_baseline(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_check_run_baseline(item: CheckRunBaseline) -> str:
    return classify_incident_baseline(item.weighted_total())
