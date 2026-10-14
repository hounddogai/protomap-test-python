"""Rolling guardrail windows: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.analysis_entry.analysis_snapshot import (
    AnalysisSnapshot,
    analysis_snapshot_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollingGuardrailWindowStatus(StrEnum):
    """Where a rolling guardrail window is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollingGuardrailWindow:
    """One rolling guardrail window, with what the planners need to act on it."""

    code: str
    label: str
    bytes_scanned: int
    column: str
    rate: float
    weight: float
    category: str
    unit: str
    sample_rate: float
    watermark: int
    notes: str
    status: RollingGuardrailWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingGuardrailWindowStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollingGuardrailWindowStatus) -> bool:
        match self.status:
            case RollingGuardrailWindowStatus.IDLE:
                match next_:
                    case RollingGuardrailWindowStatus.DRAINING | RollingGuardrailWindowStatus.STOPPED:
                        return True
                return False
            case RollingGuardrailWindowStatus.WARMING:
                match next_:
                    case RollingGuardrailWindowStatus.READY:
                        return True
                return False
            case RollingGuardrailWindowStatus.READY:
                return next_ == RollingGuardrailWindowStatus.DRAINING or next_ == RollingGuardrailWindowStatus.STOPPED
            case RollingGuardrailWindowStatus.DRAINING:
                match next_:
                    case RollingGuardrailWindowStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingGuardrailWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling guardrail window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_load(self) -> float:
        return round(self.weight + self.sample_rate, 2)

    def copy(self) -> RollingGuardrailWindow:
        return RollingGuardrailWindow(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            column=self.column,
            rate=self.rate,
            weight=self.weight,
            category=self.category,
            unit=self.unit,
            sample_rate=self.sample_rate,
            watermark=self.watermark,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_rolling_guardrail_window(code: str, label: str) -> RollingGuardrailWindow:
    """Starts a rolling guardrail window in status idle."""
    return RollingGuardrailWindow(
        code=code,
        label=label,
        bytes_scanned=0,
        column="",
        rate=0.0,
        weight=0.0,
        category="",
        unit="",
        sample_rate=0.0,
        watermark=0,
        notes="",
        status=RollingGuardrailWindowStatus.IDLE,
    )


class RollingGuardrailWindowRule(Protocol):
    """A rule a rolling guardrail window must pass. Check returns its problems, or none."""

    def check(self, item: RollingGuardrailWindow) -> list[str]: ...


@dataclass
class RollingGuardrailWindowCategoryLengthRule:
    max_length: int

    def check(self, item: RollingGuardrailWindow) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingGuardrailWindowLabelLengthRule:
    max_length: int

    def check(self, item: RollingGuardrailWindow) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingGuardrailWindowRequiredCodeRule:
    message: str

    def check(self, item: RollingGuardrailWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingGuardrailWindowRateRangeRule:
    min: float
    max: float

    def check(self, item: RollingGuardrailWindow) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class RollingGuardrailWindowAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RollingGuardrailWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class RollingGuardrailWindowRequiredCategoryRule:
    message: str

    def check(self, item: RollingGuardrailWindow) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingGuardrailWindowValidator:
    """Runs every rule of a rolling guardrail window."""

    rules: list[RollingGuardrailWindowRule]

    def validate(self, item: RollingGuardrailWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingGuardrailWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingGuardrailWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_guardrail_window_validator() -> RollingGuardrailWindowValidator:
    return RollingGuardrailWindowValidator(
        rules=[RollingGuardrailWindowCategoryLengthRule(max_length=64), RollingGuardrailWindowLabelLengthRule(max_length=255), RollingGuardrailWindowRequiredCodeRule(message="rolling guardrail window needs this field"), RollingGuardrailWindowRateRangeRule(min=5.9, max=4901.4), RollingGuardrailWindowAllowedCodeRule(allowed=["legacy", "manual"]), RollingGuardrailWindowRequiredCategoryRule(message="rolling guardrail window needs this field")],
    )


class RollingGuardrailWindowStore(Protocol):
    """Keeps rolling guardrail windows by code."""

    def find(self, code: str) -> RollingGuardrailWindow | None: ...

    def save(self, item: RollingGuardrailWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingGuardrailWindow]: ...


@dataclass
class MemoryRollingGuardrailWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingGuardrailWindow]
    order: list[str]

    def find(self, code: str) -> RollingGuardrailWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingGuardrailWindow) -> None:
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

    def list(self) -> list[RollingGuardrailWindow]:
        out: list[RollingGuardrailWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_guardrail_window_store() -> RollingGuardrailWindowStore:
    return MemoryRollingGuardrailWindowStore(items={}, order=[])


@dataclass
class CachedRollingGuardrailWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingGuardrailWindowStore
    entries: dict[str, RollingGuardrailWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingGuardrailWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingGuardrailWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingGuardrailWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingGuardrailWindow]:
        return self.inner.list()


def new_cached_rolling_guardrail_window_store(
    inner: MemoryRollingGuardrailWindowStore,
    ttl: int,
    clock: Clock,
) -> RollingGuardrailWindowStore:
    return CachedRollingGuardrailWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingGuardrailWindowQuery:
    """Selects rolling guardrail windows. Empty fields match all."""

    category: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingGuardrailWindow) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingGuardrailWindow]) -> list[RollingGuardrailWindow]:
        matched: list[RollingGuardrailWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_guardrail_windows(
    store: RollingGuardrailWindowStore,
    query: RollingGuardrailWindowQuery,
) -> list[RollingGuardrailWindow]:
    return query.apply(store.list())


class RollingGuardrailWindowFactor(Protocol):
    """One step of the rolling guardrail window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingGuardrailWindow, value: float) -> float: ...


@dataclass
class PercentRollingGuardrailWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingGuardrailWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRollingGuardrailWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingGuardrailWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRollingGuardrailWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingGuardrailWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CategoryRollingGuardrailWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: RollingGuardrailWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumRollingGuardrailWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingGuardrailWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingGuardrailWindowEngine:
    """Runs the rolling guardrail window steps in order and keeps a trace of each."""

    steps: list[RollingGuardrailWindowFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingGuardrailWindow) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingGuardrailWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_guardrail_window_engine() -> RollingGuardrailWindowEngine:
    return RollingGuardrailWindowEngine(
        steps=[PercentRollingGuardrailWindowAdjuster(percent=10.5), TieredRollingGuardrailWindowAdjuster(bounds=[1396.0, 2218.0, 5695.0, 7278.0], rates=[0.95, 0.94, 1.11, 1.09]), RoundingRollingGuardrailWindowAdjuster(step=5.0), CategoryRollingGuardrailWindowAdjuster(factors={"north": 0.73, "retail": 0.75}), MinimumRollingGuardrailWindowAdjuster(minimum=11.8)],
        trace=[],
        floor=4.1,
        ceiling=25927.4,
    )


@dataclass
class RollingGuardrailWindowView:
    """How screens and exports show a rolling guardrail window."""

    code_text: str
    label: str
    bytes_scanned: str
    column_text: str
    rate: str
    weight: str
    category: str
    unit: str
    sample_rate_text: str
    watermark: str
    notes: str
    status_label: str


def to_rolling_guardrail_window_view(item: RollingGuardrailWindow) -> RollingGuardrailWindowView:
    return RollingGuardrailWindowView(
        code_text=truncate(item.code, 120),
        label=item.label,
        bytes_scanned=str(item.bytes_scanned),
        column_text=truncate(item.column, 40),
        rate=format(item.rate, ".2f"),
        weight=format(item.weight, ".2f"),
        category=item.category,
        unit=truncate(item.unit, 80),
        sample_rate_text=format(item.sample_rate, ".2f"),
        watermark=str(item.watermark),
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_guardrail_window_views(items: list[RollingGuardrailWindow]) -> list[RollingGuardrailWindowView]:
    views: list[RollingGuardrailWindowView] = []
    for item in items:
        views.append(to_rolling_guardrail_window_view(item))
    return views


def sum_rolling_guardrail_window_view(view: RollingGuardrailWindowView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_rate = float(view.rate)
    parsed_weight = float(view.weight)
    return float(parsed_bytes_scanned) + parsed_rate + parsed_weight


@dataclass
class RollingGuardrailWindowService:
    """Moves rolling guardrail windows through their life cycle and keeps a journal of what it did."""

    store: RollingGuardrailWindowStore
    validator: RollingGuardrailWindowValidator
    clock: Clock
    journal: list[str]
    engine: RollingGuardrailWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling guardrail window {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingGuardrailWindowStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling guardrail window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingGuardrailWindowStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling guardrail window {code} not found")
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


def new_rolling_guardrail_window_service(
    store: RollingGuardrailWindowStore,
    clock: Clock,
) -> RollingGuardrailWindowService:
    return RollingGuardrailWindowService(
        store=store,
        validator=default_rolling_guardrail_window_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_guardrail_window_engine(),
    )


def rolling_guardrail_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def rolling_guardrail_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76140.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76140.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_guardrail_window_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_rolling_guardrail_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-guardrail-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_analysis_snapshots_for_window(items: list[AnalysisSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_rolling_guardrail_windows_from_snapshot(items: list[AnalysisSnapshot]) -> list[RollingGuardrailWindow]:
    out: list[RollingGuardrailWindow] = []
    for item in items:
        derived = new_rolling_guardrail_window(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_rolling_guardrail_window(item: RollingGuardrailWindow) -> float:
    return analysis_snapshot_weight(3, True)
