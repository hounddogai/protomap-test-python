"""Weighted query cost variances: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.snapshot.warehouse_credit_variance import WarehouseCreditVariance
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WeightedQueryCostVarianceStatus(StrEnum):
    """Where a weighted query cost variance is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedQueryCostVariance:
    """The record of a weighted query cost variance and its current status."""

    code: str
    title: str
    window_days: int
    tags: list[str]
    score: float
    limit: int
    discount: float
    job_id: str
    owner_id: str
    rate: float
    status: WeightedQueryCostVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedQueryCostVarianceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedQueryCostVarianceStatus) -> bool:
        match self.status:
            case WeightedQueryCostVarianceStatus.DRAFT:
                match next_:
                    case WeightedQueryCostVarianceStatus.SUSPENDED:
                        return True
                return False
            case WeightedQueryCostVarianceStatus.PENDING:
                match next_:
                    case WeightedQueryCostVarianceStatus.CLOSED:
                        return True
                return False
            case WeightedQueryCostVarianceStatus.ACTIVE:
                return next_ == WeightedQueryCostVarianceStatus.SUSPENDED or next_ == WeightedQueryCostVarianceStatus.CLOSED
            case WeightedQueryCostVarianceStatus.SUSPENDED:
                return next_ == WeightedQueryCostVarianceStatus.CLOSED
        return False

    def move_to(self, next_: WeightedQueryCostVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted query cost variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(self.rate * float(self.limit), 2)

    def copy(self) -> WeightedQueryCostVariance:
        return WeightedQueryCostVariance(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            tags=self.tags,
            score=self.score,
            limit=self.limit,
            discount=self.discount,
            job_id=self.job_id,
            owner_id=self.owner_id,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_query_cost_variance(code: str, title: str) -> WeightedQueryCostVariance:
    """Starts a weighted query cost variance in status draft."""
    return WeightedQueryCostVariance(
        code=code,
        title=title,
        window_days=0,
        tags=[],
        score=0.0,
        limit=0,
        discount=0.0,
        job_id="",
        owner_id="",
        rate=0.0,
        status=WeightedQueryCostVarianceStatus.DRAFT,
    )


class WeightedQueryCostVarianceRule(Protocol):
    """A rule a weighted query cost variance must pass. Check returns its problems, or none."""

    def check(self, item: WeightedQueryCostVariance) -> list[str]: ...


@dataclass
class WeightedQueryCostVarianceRequiredOwnerIdRule:
    message: str

    def check(self, item: WeightedQueryCostVariance) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedQueryCostVarianceLimitRangeRule:
    min: int
    max: int

    def check(self, item: WeightedQueryCostVariance) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedQueryCostVarianceRequiredCodeRule:
    message: str

    def check(self, item: WeightedQueryCostVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedQueryCostVarianceScoreRangeRule:
    min: float
    max: float

    def check(self, item: WeightedQueryCostVariance) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedQueryCostVarianceCodePrefixRule:
    prefix: str

    def check(self, item: WeightedQueryCostVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedQueryCostVarianceValidator:
    """Runs every rule of a weighted query cost variance."""

    rules: list[WeightedQueryCostVarianceRule]

    def validate(self, item: WeightedQueryCostVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedQueryCostVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedQueryCostVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_query_cost_variance_validator() -> WeightedQueryCostVarianceValidator:
    return WeightedQueryCostVarianceValidator(
        rules=[WeightedQueryCostVarianceRequiredOwnerIdRule(message="weighted query cost variance needs an entry"), WeightedQueryCostVarianceLimitRangeRule(min=120, max=86400), WeightedQueryCostVarianceRequiredCodeRule(message="weighted query cost variance needs an entry"), WeightedQueryCostVarianceScoreRangeRule(min=7.9, max=1830.2), WeightedQueryCostVarianceCodePrefixRule(prefix="Q")],
    )


class WeightedQueryCostVarianceStore(Protocol):
    """Keeps weighted query cost variances by code."""

    def find(self, code: str) -> WeightedQueryCostVariance | None: ...

    def save(self, item: WeightedQueryCostVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedQueryCostVariance]: ...


@dataclass
class MemoryWeightedQueryCostVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedQueryCostVariance]
    order: list[str]

    def find(self, code: str) -> WeightedQueryCostVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedQueryCostVariance) -> None:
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

    def list(self) -> list[WeightedQueryCostVariance]:
        out: list[WeightedQueryCostVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_query_cost_variance_store() -> WeightedQueryCostVarianceStore:
    return MemoryWeightedQueryCostVarianceStore(items={}, order=[])


@dataclass
class CachedWeightedQueryCostVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedQueryCostVarianceStore
    entries: dict[str, WeightedQueryCostVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedQueryCostVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedQueryCostVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedQueryCostVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedQueryCostVariance]:
        return self.inner.list()


def new_cached_weighted_query_cost_variance_store(
    inner: MemoryWeightedQueryCostVarianceStore,
    ttl: int,
    clock: Clock,
) -> WeightedQueryCostVarianceStore:
    return CachedWeightedQueryCostVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedQueryCostVarianceQuery:
    """Selects weighted query cost variances. Empty fields match all."""

    title: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedQueryCostVariance) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedQueryCostVariance]) -> list[WeightedQueryCostVariance]:
        matched: list[WeightedQueryCostVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_query_cost_variances(
    store: WeightedQueryCostVarianceStore,
    query: WeightedQueryCostVarianceQuery,
) -> list[WeightedQueryCostVariance]:
    return query.apply(store.list())


class WeightedQueryCostVarianceAdjuster(Protocol):
    """One step of the weighted query cost variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedQueryCostVariance, value: float) -> float: ...


@dataclass
class CapWeightedQueryCostVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedQueryCostVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingWeightedQueryCostVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedQueryCostVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleWeightedQueryCostVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: WeightedQueryCostVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedQueryCostVarianceEngine:
    """Runs the weighted query cost variance steps in order and keeps a trace of each."""

    steps: list[WeightedQueryCostVarianceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedQueryCostVariance) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[WeightedQueryCostVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_query_cost_variance_engine() -> WeightedQueryCostVarianceEngine:
    return WeightedQueryCostVarianceEngine(
        steps=[CapWeightedQueryCostVarianceAdjuster(cap=9082.0), RoundingWeightedQueryCostVarianceAdjuster(step=0.5), TitleWeightedQueryCostVarianceAdjuster(factors={"retail": 1.29})],
        trace=[],
        floor=1.1,
        ceiling=49450.5,
    )


@dataclass
class WeightedQueryCostVarianceView:
    """How screens and exports show a weighted query cost variance."""

    code: str
    title: str
    window_days: str
    score: str
    limit: str
    discount_text: str
    job_id_text: str
    owner_id_text: str
    rate_text: str
    status_label: str


def to_weighted_query_cost_variance_view(item: WeightedQueryCostVariance) -> WeightedQueryCostVarianceView:
    return WeightedQueryCostVarianceView(
        code=item.code,
        title=truncate(item.title, 40),
        window_days=str(item.window_days),
        score=format(item.score, ".2f"),
        limit=str(item.limit),
        discount_text=format(item.discount, ".2f"),
        job_id_text=item.job_id,
        owner_id_text=item.owner_id,
        rate_text=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_query_cost_variance_views(
    items: list[WeightedQueryCostVariance],
) -> list[WeightedQueryCostVarianceView]:
    views: list[WeightedQueryCostVarianceView] = []
    for item in items:
        views.append(to_weighted_query_cost_variance_view(item))
    return views


def sum_weighted_query_cost_variance_view(view: WeightedQueryCostVarianceView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_score = float(view.score)
    parsed_limit = int(view.limit)
    return float(parsed_window_days) + parsed_score + float(parsed_limit)


@dataclass
class WeightedQueryCostVarianceCoordinator:
    """Moves weighted query cost variances through their life cycle and keeps a journal of what it did."""

    store: WeightedQueryCostVarianceStore
    validator: WeightedQueryCostVarianceValidator
    clock: Clock
    journal: list[str]
    engine: WeightedQueryCostVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted query cost variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedQueryCostVarianceStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted query cost variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedQueryCostVarianceStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted query cost variance {code} not found")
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


def new_weighted_query_cost_variance_coordinator(
    store: WeightedQueryCostVarianceStore,
    clock: Clock,
) -> WeightedQueryCostVarianceCoordinator:
    return WeightedQueryCostVarianceCoordinator(
        store=store,
        validator=default_weighted_query_cost_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_query_cost_variance_engine(),
    )


def probe_weighted_query_cost_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-query-cost-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_query_cost_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_weighted_query_cost_variance_code(code: str) -> str:
    """Puts a weighted query cost variance code in its canonical WQCV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WQCV-"):
        return clean
    return f"WQCV-{clean.replace(' ', '-')}"


def summarize_warehouse_credit_variances_for_variance(items: list[WarehouseCreditVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_weighted_query_cost_variances_from_variance(
    items: list[WarehouseCreditVariance],
) -> list[WeightedQueryCostVariance]:
    out: list[WeightedQueryCostVariance] = []
    for item in items:
        derived = new_weighted_query_cost_variance(item.code + "-next", item.label())
        out.append(derived)
    return out
