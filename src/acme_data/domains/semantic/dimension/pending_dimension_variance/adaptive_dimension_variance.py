"""Adaptive dimension variances: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveDimensionVarianceStatus(StrEnum):
    """Where a adaptive dimension variance is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveDimensionVariance:
    """One adaptive dimension variance, with what the planners need to act on it."""

    code: str
    name: str
    batch_size: int
    owner_team: str
    expires_at: int
    status: AdaptiveDimensionVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveDimensionVarianceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveDimensionVarianceStatus) -> bool:
        match self.status:
            case AdaptiveDimensionVarianceStatus.PROPOSED:
                return next_ == AdaptiveDimensionVarianceStatus.WITHDRAWN
            case AdaptiveDimensionVarianceStatus.APPROVED:
                return next_ == AdaptiveDimensionVarianceStatus.REJECTED
            case AdaptiveDimensionVarianceStatus.REJECTED:
                match next_:
                    case AdaptiveDimensionVarianceStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveDimensionVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive dimension variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_load(self) -> float:
        return round(float(self.expires_at) - float(self.batch_size), 2)

    def copy(self) -> AdaptiveDimensionVariance:
        return AdaptiveDimensionVariance(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            owner_team=self.owner_team,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_adaptive_dimension_variance(code: str, name: str) -> AdaptiveDimensionVariance:
    """Starts a adaptive dimension variance in status proposed."""
    return AdaptiveDimensionVariance(
        code=code,
        name=name,
        batch_size=0,
        owner_team="",
        expires_at=0,
        status=AdaptiveDimensionVarianceStatus.PROPOSED,
    )


class AdaptiveDimensionVarianceRule(Protocol):
    """A rule a adaptive dimension variance must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveDimensionVariance) -> list[str]: ...


@dataclass
class AdaptiveDimensionVarianceOwnerTeamLengthRule:
    max_length: int

    def check(self, item: AdaptiveDimensionVariance) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveDimensionVarianceBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveDimensionVariance) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveDimensionVarianceCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveDimensionVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveDimensionVarianceCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveDimensionVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveDimensionVarianceRequiredNameRule:
    message: str

    def check(self, item: AdaptiveDimensionVariance) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDimensionVarianceRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveDimensionVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDimensionVarianceValidator:
    """Runs every rule of a adaptive dimension variance."""

    rules: list[AdaptiveDimensionVarianceRule]

    def validate(self, item: AdaptiveDimensionVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveDimensionVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveDimensionVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_dimension_variance_validator() -> AdaptiveDimensionVarianceValidator:
    return AdaptiveDimensionVarianceValidator(
        rules=[AdaptiveDimensionVarianceOwnerTeamLengthRule(max_length=80), AdaptiveDimensionVarianceBatchSizeRangeRule(min=80, max=3600), AdaptiveDimensionVarianceCodePrefixRule(prefix="OPS"), AdaptiveDimensionVarianceCodeLengthRule(max_length=86400), AdaptiveDimensionVarianceRequiredNameRule(message="adaptive dimension variance needs this field"), AdaptiveDimensionVarianceRequiredCodeRule(message="adaptive dimension variance needs a value")],
    )


class AdaptiveDimensionVarianceStore(Protocol):
    """Keeps adaptive dimension variances by code."""

    def find(self, code: str) -> AdaptiveDimensionVariance | None: ...

    def save(self, item: AdaptiveDimensionVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveDimensionVariance]: ...


@dataclass
class MemoryAdaptiveDimensionVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveDimensionVariance]
    order: list[str]

    def find(self, code: str) -> AdaptiveDimensionVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveDimensionVariance) -> None:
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

    def list(self) -> list[AdaptiveDimensionVariance]:
        out: list[AdaptiveDimensionVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_dimension_variance_store() -> AdaptiveDimensionVarianceStore:
    return MemoryAdaptiveDimensionVarianceStore(items={}, order=[])


@dataclass
class CachedAdaptiveDimensionVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveDimensionVarianceStore
    entries: dict[str, AdaptiveDimensionVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveDimensionVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveDimensionVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveDimensionVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveDimensionVariance]:
        return self.inner.list()


def new_cached_adaptive_dimension_variance_store(
    inner: MemoryAdaptiveDimensionVarianceStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveDimensionVarianceStore:
    return CachedAdaptiveDimensionVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveDimensionVarianceQuery:
    """Selects adaptive dimension variances. Empty fields match all."""

    owner_team: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveDimensionVariance) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveDimensionVariance]) -> list[AdaptiveDimensionVariance]:
        matched: list[AdaptiveDimensionVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_dimension_variances(
    store: AdaptiveDimensionVarianceStore,
    query: AdaptiveDimensionVarianceQuery,
) -> list[AdaptiveDimensionVariance]:
    return query.apply(store.list())


class AdaptiveDimensionVarianceAdjuster(Protocol):
    """One step of the adaptive dimension variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveDimensionVariance, value: float) -> float: ...


@dataclass
class PercentAdaptiveDimensionVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveDimensionVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAdaptiveDimensionVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveDimensionVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveDimensionVarianceBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: AdaptiveDimensionVariance, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class CapAdaptiveDimensionVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveDimensionVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveDimensionVarianceEngine:
    """Runs the adaptive dimension variance steps in order and keeps a trace of each."""

    steps: list[AdaptiveDimensionVarianceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveDimensionVariance) -> float:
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

    def evaluate_all(self, items: list[AdaptiveDimensionVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_dimension_variance_engine() -> AdaptiveDimensionVarianceEngine:
    return AdaptiveDimensionVarianceEngine(
        steps=[PercentAdaptiveDimensionVarianceAdjuster(percent=-13.1), TieredAdaptiveDimensionVarianceAdjuster(bounds=[2178.0, 2243.0, 3382.0, 6959.0], rates=[0.99, 1.15, 0.83, 1.14]), AdaptiveDimensionVarianceBatchSizeOffsetAdjuster(weight=0.95), CapAdaptiveDimensionVarianceAdjuster(cap=5867.0)],
        trace=[],
        floor=1.9,
        ceiling=60672.1,
    )


@dataclass
class AdaptiveDimensionVarianceView:
    """How screens and exports show a adaptive dimension variance."""

    code_text: str
    name: str
    batch_size: str
    owner_team_text: str
    expires_at: str
    status_label: str


def to_adaptive_dimension_variance_view(item: AdaptiveDimensionVariance) -> AdaptiveDimensionVarianceView:
    return AdaptiveDimensionVarianceView(
        code_text=truncate(item.code, 40),
        name=item.name,
        batch_size=str(item.batch_size),
        owner_team_text=truncate(item.owner_team, 80),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_dimension_variance_views(
    items: list[AdaptiveDimensionVariance],
) -> list[AdaptiveDimensionVarianceView]:
    views: list[AdaptiveDimensionVarianceView] = []
    for item in items:
        views.append(to_adaptive_dimension_variance_view(item))
    return views


def sum_adaptive_dimension_variance_view(view: AdaptiveDimensionVarianceView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_expires_at = int(view.expires_at)
    return float(parsed_batch_size) + float(parsed_expires_at)


@dataclass
class AdaptiveDimensionVarianceReport:
    """Totals of adaptive dimension variances by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_adaptive_dimension_variance_report(
    title: str,
    items: list[AdaptiveDimensionVariance],
    clock: Clock,
) -> AdaptiveDimensionVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveDimensionVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveDimensionVarianceWorkflow:
    """Moves adaptive dimension variances through their life cycle and keeps a journal of what it did."""

    store: AdaptiveDimensionVarianceStore
    validator: AdaptiveDimensionVarianceValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveDimensionVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive dimension variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveDimensionVarianceStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive dimension variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveDimensionVarianceStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive dimension variance {code} not found")
        result = self.engine.compute(item)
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


def new_adaptive_dimension_variance_workflow(
    store: AdaptiveDimensionVarianceStore,
    clock: Clock,
) -> AdaptiveDimensionVarianceWorkflow:
    return AdaptiveDimensionVarianceWorkflow(
        store=store,
        validator=default_adaptive_dimension_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_dimension_variance_engine(),
    )


def probe_adaptive_dimension_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-dimension-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_adaptive_dimension_variance_code(code: str) -> str:
    """Puts a adaptive dimension variance code in its canonical ADV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ADV-"):
        return clean
    return f"ADV-{clean.replace(' ', '-')}"


def adaptive_dimension_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def adaptive_dimension_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 15470.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 15470.0:
            break
        spent += amount
        accepted += 1
    return accepted
