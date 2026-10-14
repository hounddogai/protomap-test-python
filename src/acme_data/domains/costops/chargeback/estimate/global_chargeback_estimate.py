"""Global chargeback estimates: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.variance.adaptive_idle_cluster_summary import (
    AdaptiveIdleClusterSummary,
    classify_adaptive_idle_cluster_summary,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalChargebackEstimateStatus(StrEnum):
    """Where a global chargeback estimate is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalChargebackEstimate:
    """A global chargeback estimate as the chargeback team keeps it."""

    code: str
    name: str
    ratio: float
    phone: str
    archived: bool
    rate: float
    row_count: int
    title: str
    cost: float
    minimum: float
    threshold: float
    status: GlobalChargebackEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalChargebackEstimateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalChargebackEstimateStatus) -> bool:
        match self.status:
            case GlobalChargebackEstimateStatus.REQUESTED:
                return next_ == GlobalChargebackEstimateStatus.EXPIRED
            case GlobalChargebackEstimateStatus.GRANTED:
                return next_ == GlobalChargebackEstimateStatus.EXPIRED
            case GlobalChargebackEstimateStatus.REVOKED:
                return next_ == GlobalChargebackEstimateStatus.EXPIRED
        return False

    def move_to(self, next_: GlobalChargebackEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global chargeback estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'global chargeback estimate'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.threshold + self.cost, 2)

    def copy(self) -> GlobalChargebackEstimate:
        return GlobalChargebackEstimate(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            phone=self.phone,
            archived=self.archived,
            rate=self.rate,
            row_count=self.row_count,
            title=self.title,
            cost=self.cost,
            minimum=self.minimum,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_chargeback_estimate(code: str, name: str) -> GlobalChargebackEstimate:
    """Starts a global chargeback estimate in status requested."""
    return GlobalChargebackEstimate(
        code=code,
        name=name,
        ratio=0.0,
        phone="",
        archived=False,
        rate=0.0,
        row_count=0,
        title="",
        cost=0.0,
        minimum=0.0,
        threshold=0.0,
        status=GlobalChargebackEstimateStatus.REQUESTED,
    )


class GlobalChargebackEstimateRule(Protocol):
    """A rule a global chargeback estimate must pass. Check returns its problems, or none."""

    def check(self, item: GlobalChargebackEstimate) -> list[str]: ...


@dataclass
class GlobalChargebackEstimateAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: GlobalChargebackEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is out of range"]
        return []


@dataclass
class GlobalChargebackEstimateRequiredNameRule:
    message: str

    def check(self, item: GlobalChargebackEstimate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalChargebackEstimateRowCountRangeRule:
    min: int
    max: int

    def check(self, item: GlobalChargebackEstimate) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalChargebackEstimateRequiredTitleRule:
    message: str

    def check(self, item: GlobalChargebackEstimate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalChargebackEstimateValidator:
    """Runs every rule of a global chargeback estimate."""

    rules: list[GlobalChargebackEstimateRule]

    def validate(self, item: GlobalChargebackEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalChargebackEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalChargebackEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_chargeback_estimate_validator() -> GlobalChargebackEstimateValidator:
    return GlobalChargebackEstimateValidator(
        rules=[GlobalChargebackEstimateAllowedPhoneRule(allowed=["legacy", "global", "strict"]), GlobalChargebackEstimateRequiredNameRule(message="global chargeback estimate needs an entry"), GlobalChargebackEstimateRowCountRangeRule(min=64, max=3600), GlobalChargebackEstimateRequiredTitleRule(message="global chargeback estimate needs this field")],
    )


class GlobalChargebackEstimateStore(Protocol):
    """Keeps global chargeback estimates by code."""

    def find(self, code: str) -> GlobalChargebackEstimate | None: ...

    def save(self, item: GlobalChargebackEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalChargebackEstimate]: ...


@dataclass
class MemoryGlobalChargebackEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalChargebackEstimate]
    order: list[str]

    def find(self, code: str) -> GlobalChargebackEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalChargebackEstimate) -> None:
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

    def list(self) -> list[GlobalChargebackEstimate]:
        out: list[GlobalChargebackEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_chargeback_estimate_store() -> GlobalChargebackEstimateStore:
    return MemoryGlobalChargebackEstimateStore(items={}, order=[])


@dataclass
class CachedGlobalChargebackEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalChargebackEstimateStore
    entries: dict[str, GlobalChargebackEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalChargebackEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalChargebackEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalChargebackEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalChargebackEstimate]:
        return self.inner.list()


def new_cached_global_chargeback_estimate_store(
    inner: MemoryGlobalChargebackEstimateStore,
    ttl: int,
    clock: Clock,
) -> GlobalChargebackEstimateStore:
    return CachedGlobalChargebackEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalChargebackEstimateQuery:
    """Selects global chargeback estimates. Empty fields match all."""

    name: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalChargebackEstimate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalChargebackEstimate]) -> list[GlobalChargebackEstimate]:
        matched: list[GlobalChargebackEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_chargeback_estimates(
    store: GlobalChargebackEstimateStore,
    query: GlobalChargebackEstimateQuery,
) -> list[GlobalChargebackEstimate]:
    return query.apply(store.list())


class GlobalChargebackEstimateStep(Protocol):
    """One step of the global chargeback estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalChargebackEstimate, value: float) -> float: ...


@dataclass
class TieredGlobalChargebackEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalChargebackEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingGlobalChargebackEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalChargebackEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalChargebackEstimateCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: GlobalChargebackEstimate, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class PercentGlobalChargebackEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalChargebackEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalChargebackEstimateEngine:
    """Runs the global chargeback estimate steps in order and keeps a trace of each."""

    steps: list[GlobalChargebackEstimateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalChargebackEstimate) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[GlobalChargebackEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_chargeback_estimate_engine() -> GlobalChargebackEstimateEngine:
    return GlobalChargebackEstimateEngine(
        steps=[TieredGlobalChargebackEstimateAdjuster(bounds=[297.0, 6402.0, 8856.0, 9013.0], rates=[1.0, 0.94, 0.87, 1.06]), RoundingGlobalChargebackEstimateAdjuster(step=1.0), GlobalChargebackEstimateCostOffsetAdjuster(weight=1.79), PercentGlobalChargebackEstimateAdjuster(percent=-15.8)],
        trace=[],
        floor=2.9,
        ceiling=99818.3,
    )


@dataclass
class GlobalChargebackEstimateView:
    """How screens and exports show a global chargeback estimate."""

    code: str
    name: str
    ratio: str
    phone: str
    archived: str
    rate: str
    row_count: str
    title: str
    cost_text: str
    minimum: str
    threshold_text: str
    status_label: str


def to_global_chargeback_estimate_view(item: GlobalChargebackEstimate) -> GlobalChargebackEstimateView:
    return GlobalChargebackEstimateView(
        code=item.code,
        name=item.name,
        ratio=format(item.ratio, ".2f"),
        phone=truncate(item.phone, 120),
        archived=f"{item.archived}",
        rate=format(item.rate, ".2f"),
        row_count=str(item.row_count),
        title=truncate(item.title, 120),
        cost_text=format(item.cost, ".2f"),
        minimum=format(item.minimum, ".2f"),
        threshold_text=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_chargeback_estimate_views(
    items: list[GlobalChargebackEstimate],
) -> list[GlobalChargebackEstimateView]:
    views: list[GlobalChargebackEstimateView] = []
    for item in items:
        views.append(to_global_chargeback_estimate_view(item))
    return views


def sum_global_chargeback_estimate_view(view: GlobalChargebackEstimateView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_rate = float(view.rate)
    parsed_row_count = int(view.row_count)
    return parsed_ratio + parsed_rate + float(parsed_row_count)


@dataclass
class GlobalChargebackEstimateService:
    """Moves global chargeback estimates through their life cycle and keeps a journal of what it did."""

    store: GlobalChargebackEstimateStore
    validator: GlobalChargebackEstimateValidator
    clock: Clock
    journal: list[str]
    engine: GlobalChargebackEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global chargeback estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalChargebackEstimateStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global chargeback estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalChargebackEstimateStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global chargeback estimate {code} not found")
        result = self.engine.compute(item)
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


def new_global_chargeback_estimate_service(
    store: GlobalChargebackEstimateStore,
    clock: Clock,
) -> GlobalChargebackEstimateService:
    return GlobalChargebackEstimateService(
        store=store,
        validator=default_global_chargeback_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_global_chargeback_estimate_engine(),
    )


def normalize_global_chargeback_estimate_code(code: str) -> str:
    """Puts a global chargeback estimate code in its canonical GCE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GCE-"):
        return clean
    return f"GCE-{clean.replace(' ', '-')}"


def probe_global_chargeback_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-chargeback-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_global_chargeback_estimate(score: float) -> str:
    """Names the band a global chargeback estimate score falls in."""
    if score < 2.2:
        return "high"
    if score < 30.1:
        return "minimal"
    if score < 96.6:
        return "ok"
    return "elevated"


def summarize_adaptive_idle_cluster_summaries_for_estimate(
    items: list[AdaptiveIdleClusterSummary],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_global_chargeback_estimates_from_summary(
    items: list[AdaptiveIdleClusterSummary],
) -> list[GlobalChargebackEstimate]:
    out: list[GlobalChargebackEstimate] = []
    for item in items:
        derived = new_global_chargeback_estimate(item.code + "-next", item.label())
        out.append(derived)
    return out


def match_global_chargeback_estimate(item: GlobalChargebackEstimate) -> str:
    return classify_adaptive_idle_cluster_summary(item.projected_volume())
