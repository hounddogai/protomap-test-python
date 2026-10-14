"""Fallback evaluation estimates: the record, its validation rules, stores, calculation, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.shadow_ledger.batched_shadow_plan import normalize_batched_shadow_plan_code
from acme_data.domains.mlops.shadow.shadow_ledger.tiered_shadow_ledger import TieredShadowLedger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class FallbackEvaluationEstimateStatus(StrEnum):
    """Where a fallback evaluation estimate is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackEvaluationEstimate:
    """The record of a fallback evaluation estimate and its current status."""

    code: str
    label: str
    expires_at: int
    visible: bool
    row_count: int
    retries: int
    accuracy: float
    ceiling: float
    phone: str
    rate: float
    status: FallbackEvaluationEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackEvaluationEstimateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackEvaluationEstimateStatus) -> bool:
        match self.status:
            case FallbackEvaluationEstimateStatus.IDLE:
                match next_:
                    case FallbackEvaluationEstimateStatus.WARMING | FallbackEvaluationEstimateStatus.STOPPED:
                        return True
                return False
            case FallbackEvaluationEstimateStatus.WARMING:
                return next_ == FallbackEvaluationEstimateStatus.STOPPED
            case FallbackEvaluationEstimateStatus.READY:
                match next_:
                    case FallbackEvaluationEstimateStatus.DRAINING | FallbackEvaluationEstimateStatus.STOPPED:
                        return True
                return False
            case FallbackEvaluationEstimateStatus.DRAINING:
                return next_ == FallbackEvaluationEstimateStatus.STOPPED
        return False

    def move_to(self, next_: FallbackEvaluationEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback evaluation estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_total(self) -> float:
        return round(float(self.retries) * self.ceiling, 2)

    def copy(self) -> FallbackEvaluationEstimate:
        return FallbackEvaluationEstimate(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            visible=self.visible,
            row_count=self.row_count,
            retries=self.retries,
            accuracy=self.accuracy,
            ceiling=self.ceiling,
            phone=self.phone,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_evaluation_estimate(code: str, label: str) -> FallbackEvaluationEstimate:
    """Starts a fallback evaluation estimate in status idle."""
    return FallbackEvaluationEstimate(
        code=code,
        label=label,
        expires_at=0,
        visible=False,
        row_count=0,
        retries=0,
        accuracy=0.0,
        ceiling=0.0,
        phone="",
        rate=0.0,
        status=FallbackEvaluationEstimateStatus.IDLE,
    )


class FallbackEvaluationEstimateRule(Protocol):
    """A rule a fallback evaluation estimate must pass. Check returns its problems, or none."""

    def check(self, item: FallbackEvaluationEstimate) -> list[str]: ...


@dataclass
class FallbackEvaluationEstimateRowCountRangeRule:
    min: int
    max: int

    def check(self, item: FallbackEvaluationEstimate) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class FallbackEvaluationEstimateCodeLengthRule:
    max_length: int

    def check(self, item: FallbackEvaluationEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackEvaluationEstimateRequiredCodeRule:
    message: str

    def check(self, item: FallbackEvaluationEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackEvaluationEstimatePhoneLengthRule:
    max_length: int

    def check(self, item: FallbackEvaluationEstimate) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackEvaluationEstimateValidator:
    """Runs every rule of a fallback evaluation estimate."""

    rules: list[FallbackEvaluationEstimateRule]

    def validate(self, item: FallbackEvaluationEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackEvaluationEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackEvaluationEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_evaluation_estimate_validator() -> FallbackEvaluationEstimateValidator:
    return FallbackEvaluationEstimateValidator(
        rules=[FallbackEvaluationEstimateRowCountRangeRule(min=32, max=64), FallbackEvaluationEstimateCodeLengthRule(max_length=255), FallbackEvaluationEstimateRequiredCodeRule(message="fallback evaluation estimate needs this field"), FallbackEvaluationEstimatePhoneLengthRule(max_length=3600)],
    )


class FallbackEvaluationEstimateStore(Protocol):
    """Keeps fallback evaluation estimates by code."""

    def find(self, code: str) -> FallbackEvaluationEstimate | None: ...

    def save(self, item: FallbackEvaluationEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackEvaluationEstimate]: ...


@dataclass
class MemoryFallbackEvaluationEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackEvaluationEstimate]
    order: list[str]

    def find(self, code: str) -> FallbackEvaluationEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackEvaluationEstimate) -> None:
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

    def list(self) -> list[FallbackEvaluationEstimate]:
        out: list[FallbackEvaluationEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_evaluation_estimate_store() -> FallbackEvaluationEstimateStore:
    return MemoryFallbackEvaluationEstimateStore(items={}, order=[])


@dataclass
class CachedFallbackEvaluationEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackEvaluationEstimateStore
    entries: dict[str, FallbackEvaluationEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackEvaluationEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackEvaluationEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackEvaluationEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackEvaluationEstimate]:
        return self.inner.list()


def new_cached_fallback_evaluation_estimate_store(
    inner: MemoryFallbackEvaluationEstimateStore,
    ttl: int,
    clock: Clock,
) -> FallbackEvaluationEstimateStore:
    return CachedFallbackEvaluationEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackEvaluationEstimateQuery:
    """Selects fallback evaluation estimates. Empty fields match all."""

    label: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackEvaluationEstimate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackEvaluationEstimate]) -> list[FallbackEvaluationEstimate]:
        matched: list[FallbackEvaluationEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_evaluation_estimates(
    store: FallbackEvaluationEstimateStore,
    query: FallbackEvaluationEstimateQuery,
) -> list[FallbackEvaluationEstimate]:
    return query.apply(store.list())


class FallbackEvaluationEstimateFactor(Protocol):
    """One step of the fallback evaluation estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackEvaluationEstimate, value: float) -> float: ...


@dataclass
class TieredFallbackEvaluationEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackEvaluationEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumFallbackEvaluationEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackEvaluationEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackEvaluationEstimateRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: FallbackEvaluationEstimate, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class FlaggedFallbackEvaluationEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackEvaluationEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelFallbackEvaluationEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: FallbackEvaluationEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackEvaluationEstimateEngine:
    """Runs the fallback evaluation estimate steps in order and keeps a trace of each."""

    steps: list[FallbackEvaluationEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackEvaluationEstimate) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[FallbackEvaluationEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_evaluation_estimate_engine(flags: Registry) -> FallbackEvaluationEstimateEngine:
    return FallbackEvaluationEstimateEngine(
        steps=[TieredFallbackEvaluationEstimateAdjuster(bounds=[3477.0, 4559.0, 7487.0], rates=[0.91, 0.81, 1.0]), MinimumFallbackEvaluationEstimateAdjuster(minimum=24.4), FallbackEvaluationEstimateRateOffsetAdjuster(weight=0.01), FlaggedFallbackEvaluationEstimateAdjuster(flags=flags, flag="fallback-evaluation-estimate-capped", percent=5.8), LabelFallbackEvaluationEstimateAdjuster(factors={"online": 1.05, "retail": 0.83, "central": 1.34})],
        trace=[],
        floor=1.2,
        ceiling=94098.3,
    )


@dataclass
class FallbackEvaluationEstimateDesk:
    """Moves fallback evaluation estimates through their life cycle and keeps a journal of what it did."""

    store: FallbackEvaluationEstimateStore
    validator: FallbackEvaluationEstimateValidator
    clock: Clock
    journal: list[str]
    engine: FallbackEvaluationEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback evaluation estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackEvaluationEstimateStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback evaluation estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackEvaluationEstimateStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback evaluation estimate {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_evaluation_estimate_desk(
    store: FallbackEvaluationEstimateStore,
    clock: Clock,
    flags: Registry,
) -> FallbackEvaluationEstimateDesk:
    return FallbackEvaluationEstimateDesk(
        store=store,
        validator=default_fallback_evaluation_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_evaluation_estimate_engine(flags),
    )


def merge_fallback_evaluation_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_fallback_evaluation_estimate(score: float) -> str:
    """Names the band a fallback evaluation estimate score falls in."""
    if score < 36.4:
        return "medium"
    if score < 83.7:
        return "minimal"
    if score < 89.3:
        return "watch"
    return "critical"


def normalize_fallback_evaluation_estimate_code(code: str) -> str:
    """Puts a fallback evaluation estimate code in its canonical FEE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FEE-"):
        return clean
    return f"FEE-{clean.replace(' ', '-')}"


def summarize_tiered_shadow_ledgers_for_estimate(items: list[TieredShadowLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_fallback_evaluation_estimates_from_ledger(
    items: list[TieredShadowLedger],
) -> list[FallbackEvaluationEstimate]:
    out: list[FallbackEvaluationEstimate] = []
    for item in items:
        derived = new_fallback_evaluation_estimate(item.code + "-next", item.label())
        out.append(derived)
    return out


def plan_fallback_evaluation_estimate(item: FallbackEvaluationEstimate) -> str:
    return normalize_batched_shadow_plan_code(item.code)
