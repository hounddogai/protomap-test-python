"""Dimension claims: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.digest.dimension_metric import DimensionMetric
from acme_data.domains.semantic.dimension.digest.dimension_quota import dimension_quota_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DimensionClaimStatus(StrEnum):
    """Where a dimension claim is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DimensionClaim:
    """A dimension claim as the dimension team keeps it."""

    code: str
    label: str
    revision: int
    currency: str
    rate: float
    created_at: int
    status: DimensionClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionClaimStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DimensionClaimStatus) -> bool:
        match self.status:
            case DimensionClaimStatus.PLANNED:
                return next_ == DimensionClaimStatus.SCHEDULED
            case DimensionClaimStatus.SCHEDULED:
                match next_:
                    case DimensionClaimStatus.COMPLETED | DimensionClaimStatus.CANCELLED:
                        return True
                return False
            case DimensionClaimStatus.IN_PROGRESS:
                match next_:
                    case DimensionClaimStatus.CANCELLED:
                        return True
                return False
            case DimensionClaimStatus.COMPLETED:
                return next_ == DimensionClaimStatus.CANCELLED
        return False

    def move_to(self, next_: DimensionClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_exposure(self) -> float:
        return round(float(self.revision) * self.rate, 2)

    def copy(self) -> DimensionClaim:
        return DimensionClaim(
            code=self.code,
            label=self.label,
            revision=self.revision,
            currency=self.currency,
            rate=self.rate,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_dimension_claim(code: str, label: str) -> DimensionClaim:
    """Starts a dimension claim in status planned."""
    return DimensionClaim(
        code=code,
        label=label,
        revision=0,
        currency="",
        rate=0.0,
        created_at=0,
        status=DimensionClaimStatus.PLANNED,
    )


class DimensionClaimRule(Protocol):
    """A rule a dimension claim must pass. Check returns its problems, or none."""

    def check(self, item: DimensionClaim) -> list[str]: ...


@dataclass
class DimensionClaimRevisionRangeRule:
    min: int
    max: int

    def check(self, item: DimensionClaim) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class DimensionClaimRequiredCodeRule:
    message: str

    def check(self, item: DimensionClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionClaimRequiredCurrencyRule:
    message: str

    def check(self, item: DimensionClaim) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionClaimCodePrefixRule:
    prefix: str

    def check(self, item: DimensionClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DimensionClaimRequiredLabelRule:
    message: str

    def check(self, item: DimensionClaim) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionClaimCurrencyLengthRule:
    max_length: int

    def check(self, item: DimensionClaim) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionClaimValidator:
    """Runs every rule of a dimension claim."""

    rules: list[DimensionClaimRule]

    def validate(self, item: DimensionClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DimensionClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_claim_validator() -> DimensionClaimValidator:
    return DimensionClaimValidator(
        rules=[DimensionClaimRevisionRangeRule(min=120, max=3600), DimensionClaimRequiredCodeRule(message="dimension claim needs an entry"), DimensionClaimRequiredCurrencyRule(message="dimension claim needs an entry"), DimensionClaimCodePrefixRule(prefix="OPS"), DimensionClaimRequiredLabelRule(message="dimension claim needs this field"), DimensionClaimCurrencyLengthRule(max_length=16)],
    )


class DimensionClaimStore(Protocol):
    """Keeps dimension claims by code."""

    def find(self, code: str) -> DimensionClaim | None: ...

    def save(self, item: DimensionClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionClaim]: ...


@dataclass
class MemoryDimensionClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionClaim]
    order: list[str]

    def find(self, code: str) -> DimensionClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionClaim) -> None:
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

    def list(self) -> list[DimensionClaim]:
        out: list[DimensionClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_claim_store() -> DimensionClaimStore:
    return MemoryDimensionClaimStore(items={}, order=[])


@dataclass
class CachedDimensionClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionClaimStore
    entries: dict[str, DimensionClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionClaim]:
        return self.inner.list()


def new_cached_dimension_claim_store(
    inner: MemoryDimensionClaimStore,
    ttl: int,
    clock: Clock,
) -> DimensionClaimStore:
    return CachedDimensionClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionClaimQuery:
    """Selects dimension claims. Empty fields match all."""

    label: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionClaim) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionClaim]) -> list[DimensionClaim]:
        matched: list[DimensionClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_claims(store: DimensionClaimStore, query: DimensionClaimQuery) -> list[DimensionClaim]:
    return query.apply(store.list())


class DimensionClaimAdjuster(Protocol):
    """One step of the dimension claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionClaim, value: float) -> float: ...


@dataclass
class FlaggedDimensionClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DimensionClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDimensionClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DimensionClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DimensionClaimRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: DimensionClaim, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class PercentDimensionClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DimensionClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelDimensionClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: DimensionClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDimensionClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DimensionClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DimensionClaimEngine:
    """Runs the dimension claim steps in order and keeps a trace of each."""

    steps: list[DimensionClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DimensionClaim) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DimensionClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_dimension_claim_engine(flags: Registry) -> DimensionClaimEngine:
    return DimensionClaimEngine(
        steps=[FlaggedDimensionClaimAdjuster(flags=flags, flag="dimension-claim-pending", percent=5.0), TieredDimensionClaimAdjuster(bounds=[2645.0, 3592.0], rates=[1.02, 1.02]), DimensionClaimRateOffsetAdjuster(weight=1.35), PercentDimensionClaimAdjuster(percent=-2.9), LabelDimensionClaimAdjuster(factors={"online": 0.79}), RoundingDimensionClaimAdjuster(step=1.0)],
        trace=[],
        floor=0.5,
        ceiling=18718.3,
    )


@dataclass
class DimensionClaimView:
    """How screens and exports show a dimension claim."""

    code: str
    label: str
    revision: str
    currency: str
    rate: str
    created_at: str
    status_label: str


def to_dimension_claim_view(item: DimensionClaim) -> DimensionClaimView:
    return DimensionClaimView(
        code=truncate(item.code, 120),
        label=item.label,
        revision=str(item.revision),
        currency=item.currency,
        rate=format(item.rate, ".2f"),
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_dimension_claim_views(items: list[DimensionClaim]) -> list[DimensionClaimView]:
    views: list[DimensionClaimView] = []
    for item in items:
        views.append(to_dimension_claim_view(item))
    return views


def sum_dimension_claim_view(view: DimensionClaimView) -> float:
    parsed_revision = int(view.revision)
    parsed_rate = float(view.rate)
    parsed_created_at = int(view.created_at)
    return float(parsed_revision) + parsed_rate + float(parsed_created_at)


@dataclass
class DimensionClaimReport:
    """Totals of dimension claims by label."""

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


def build_dimension_claim_report(title: str, items: list[DimensionClaim], clock: Clock) -> DimensionClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return DimensionClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DimensionClaimService:
    """Moves dimension claims through their life cycle and keeps a journal of what it did."""

    store: DimensionClaimStore
    validator: DimensionClaimValidator
    clock: Clock
    journal: list[str]
    engine: DimensionClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(DimensionClaimStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DimensionClaimStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension claim {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_dimension_claim_service(store: DimensionClaimStore, clock: Clock, flags: Registry) -> DimensionClaimService:
    return DimensionClaimService(
        store=store,
        validator=default_dimension_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_dimension_claim_engine(flags),
    )


def classify_dimension_claim(score: float) -> str:
    """Names the band a dimension claim score falls in."""
    if score < 56.7:
        return "critical"
    if score < 72.9:
        return "elevated"
    if score < 83.9:
        return "medium"
    if score < 95.5:
        return "ok"
    return "high"


def dimension_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.86
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_dimension_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dimension-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_dimension_metrics_for_claim(items: list[DimensionMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_dimension_claims_from_metric(items: list[DimensionMetric]) -> list[DimensionClaim]:
    out: list[DimensionClaim] = []
    for item in items:
        derived = new_dimension_claim(item.code + "-draft", item.label())
        out.append(derived)
    return out


def plan_dimension_claim(item: DimensionClaim) -> float:
    return dimension_quota_weight(2, True)
