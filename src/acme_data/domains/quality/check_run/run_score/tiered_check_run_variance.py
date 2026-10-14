"""Tiered check run variances: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TieredCheckRunVarianceStatus(StrEnum):
    """Where a tiered check run variance is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredCheckRunVariance:
    """A tiered check run variance. Its code is unique within a tenant."""

    code: str
    label: str
    reviewer: str
    window_days: int
    source: str
    discount: float
    null_ratio: float
    drift: float
    budget: float
    status: TieredCheckRunVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredCheckRunVarianceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredCheckRunVarianceStatus) -> bool:
        match self.status:
            case TieredCheckRunVarianceStatus.DRAFT:
                return next_ == TieredCheckRunVarianceStatus.SUSPENDED
            case TieredCheckRunVarianceStatus.PENDING:
                return next_ == TieredCheckRunVarianceStatus.CLOSED
            case TieredCheckRunVarianceStatus.ACTIVE:
                match next_:
                    case TieredCheckRunVarianceStatus.SUSPENDED:
                        return True
                return False
            case TieredCheckRunVarianceStatus.SUSPENDED:
                match next_:
                    case TieredCheckRunVarianceStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredCheckRunVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered check run variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_load(self) -> float:
        return round(self.drift - float(self.window_days), 2)

    def copy(self) -> TieredCheckRunVariance:
        return TieredCheckRunVariance(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            window_days=self.window_days,
            source=self.source,
            discount=self.discount,
            null_ratio=self.null_ratio,
            drift=self.drift,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_tiered_check_run_variance(code: str, label: str) -> TieredCheckRunVariance:
    """Starts a tiered check run variance in status draft."""
    return TieredCheckRunVariance(
        code=code,
        label=label,
        reviewer="",
        window_days=0,
        source="",
        discount=0.0,
        null_ratio=0.0,
        drift=0.0,
        budget=0.0,
        status=TieredCheckRunVarianceStatus.DRAFT,
    )


class TieredCheckRunVarianceRule(Protocol):
    """A rule a tiered check run variance must pass. Check returns its problems, or none."""

    def check(self, item: TieredCheckRunVariance) -> list[str]: ...


@dataclass
class TieredCheckRunVarianceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredCheckRunVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class TieredCheckRunVarianceReviewerLengthRule:
    max_length: int

    def check(self, item: TieredCheckRunVariance) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredCheckRunVarianceSourceLengthRule:
    max_length: int

    def check(self, item: TieredCheckRunVariance) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredCheckRunVarianceRequiredLabelRule:
    message: str

    def check(self, item: TieredCheckRunVariance) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredCheckRunVarianceDriftRangeRule:
    min: float
    max: float

    def check(self, item: TieredCheckRunVariance) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class TieredCheckRunVarianceRequiredReviewerRule:
    message: str

    def check(self, item: TieredCheckRunVariance) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredCheckRunVarianceValidator:
    """Runs every rule of a tiered check run variance."""

    rules: list[TieredCheckRunVarianceRule]

    def validate(self, item: TieredCheckRunVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredCheckRunVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredCheckRunVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_check_run_variance_validator() -> TieredCheckRunVarianceValidator:
    return TieredCheckRunVarianceValidator(
        rules=[TieredCheckRunVarianceAllowedCodeRule(allowed=["strict", "capped", "lenient"]), TieredCheckRunVarianceReviewerLengthRule(max_length=64), TieredCheckRunVarianceSourceLengthRule(max_length=1000), TieredCheckRunVarianceRequiredLabelRule(message="tiered check run variance needs a value"), TieredCheckRunVarianceDriftRangeRule(min=7.9, max=4575.7), TieredCheckRunVarianceRequiredReviewerRule(message="tiered check run variance needs a value")],
    )


class TieredCheckRunVarianceStore(Protocol):
    """Keeps tiered check run variances by code."""

    def find(self, code: str) -> TieredCheckRunVariance | None: ...

    def save(self, item: TieredCheckRunVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredCheckRunVariance]: ...


@dataclass
class MemoryTieredCheckRunVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredCheckRunVariance]
    order: list[str]

    def find(self, code: str) -> TieredCheckRunVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredCheckRunVariance) -> None:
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

    def list(self) -> list[TieredCheckRunVariance]:
        out: list[TieredCheckRunVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_check_run_variance_store() -> TieredCheckRunVarianceStore:
    return MemoryTieredCheckRunVarianceStore(items={}, order=[])


@dataclass
class CachedTieredCheckRunVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredCheckRunVarianceStore
    entries: dict[str, TieredCheckRunVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredCheckRunVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredCheckRunVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredCheckRunVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredCheckRunVariance]:
        return self.inner.list()


def new_cached_tiered_check_run_variance_store(
    inner: MemoryTieredCheckRunVarianceStore,
    ttl: int,
    clock: Clock,
) -> TieredCheckRunVarianceStore:
    return CachedTieredCheckRunVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredCheckRunVarianceQuery:
    """Selects tiered check run variances. Empty fields match all."""

    source: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredCheckRunVariance) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredCheckRunVariance]) -> list[TieredCheckRunVariance]:
        matched: list[TieredCheckRunVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_check_run_variances(
    store: TieredCheckRunVarianceStore,
    query: TieredCheckRunVarianceQuery,
) -> list[TieredCheckRunVariance]:
    return query.apply(store.list())


class TieredCheckRunVarianceModifier(Protocol):
    """One step of the tiered check run variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredCheckRunVariance, value: float) -> float: ...


@dataclass
class TieredTieredCheckRunVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredCheckRunVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingTieredCheckRunVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredCheckRunVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredCheckRunVarianceDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: TieredCheckRunVariance, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class CapTieredCheckRunVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredCheckRunVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentTieredCheckRunVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredCheckRunVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCheckRunVarianceEngine:
    """Runs the tiered check run variance steps in order and keeps a trace of each."""

    steps: list[TieredCheckRunVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredCheckRunVariance) -> float:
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

    def evaluate_all(self, items: list[TieredCheckRunVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_check_run_variance_engine() -> TieredCheckRunVarianceEngine:
    return TieredCheckRunVarianceEngine(
        steps=[TieredTieredCheckRunVarianceAdjuster(bounds=[2331.0, 7046.0, 7573.0], rates=[1.1, 1.11, 1.17]), RoundingTieredCheckRunVarianceAdjuster(step=0.05), TieredCheckRunVarianceDriftOffsetAdjuster(weight=1.48), CapTieredCheckRunVarianceAdjuster(cap=970.0), PercentTieredCheckRunVarianceAdjuster(percent=-19.5)],
        trace=[],
        floor=3.3,
        ceiling=42846.3,
    )


@dataclass
class TieredCheckRunVarianceView:
    """How screens and exports show a tiered check run variance."""

    code: str
    label: str
    reviewer: str
    window_days_text: str
    source_text: str
    discount: str
    null_ratio: str
    drift: str
    budget_text: str
    status_label: str


def to_tiered_check_run_variance_view(item: TieredCheckRunVariance) -> TieredCheckRunVarianceView:
    return TieredCheckRunVarianceView(
        code=item.code,
        label=item.label,
        reviewer=item.reviewer,
        window_days_text=str(item.window_days),
        source_text=item.source,
        discount=format(item.discount, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        drift=format(item.drift, ".2f"),
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_check_run_variance_views(items: list[TieredCheckRunVariance]) -> list[TieredCheckRunVarianceView]:
    views: list[TieredCheckRunVarianceView] = []
    for item in items:
        views.append(to_tiered_check_run_variance_view(item))
    return views


def sum_tiered_check_run_variance_view(view: TieredCheckRunVarianceView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_discount = float(view.discount)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_window_days) + parsed_discount + parsed_null_ratio


@dataclass
class TieredCheckRunVarianceManager:
    """Moves tiered check run variances through their life cycle and keeps a journal of what it did."""

    store: TieredCheckRunVarianceStore
    validator: TieredCheckRunVarianceValidator
    clock: Clock
    journal: list[str]
    engine: TieredCheckRunVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered check run variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredCheckRunVarianceStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered check run variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredCheckRunVarianceStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered check run variance {code} not found")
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


def new_tiered_check_run_variance_manager(
    store: TieredCheckRunVarianceStore,
    clock: Clock,
) -> TieredCheckRunVarianceManager:
    return TieredCheckRunVarianceManager(
        store=store,
        validator=default_tiered_check_run_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_check_run_variance_engine(),
    )


def merge_tiered_check_run_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_check_run_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_check_run_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3017.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3017.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_tiered_check_run_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-check-run-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
