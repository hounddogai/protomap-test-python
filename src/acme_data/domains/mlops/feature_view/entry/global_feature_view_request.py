"""Global feature view requests: the record, its validation rules, stores, calculation, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.forecast.batched_evaluation_forecast import (
    batched_evaluation_forecast_weight,
)
from acme_data.domains.mlops.evaluation.forecast.evaluation_entry import EvaluationEntry
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalFeatureViewRequestStatus(StrEnum):
    """Where a global feature view request is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalFeatureViewRequest:
    """The record of a global feature view request and its current status."""

    code: str
    name: str
    locale: str
    sample_rate: float
    cost: float
    status: GlobalFeatureViewRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalFeatureViewRequestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalFeatureViewRequestStatus) -> bool:
        match self.status:
            case GlobalFeatureViewRequestStatus.DRAFT:
                return next_ == GlobalFeatureViewRequestStatus.PENDING or next_ == GlobalFeatureViewRequestStatus.CLOSED
            case GlobalFeatureViewRequestStatus.PENDING:
                match next_:
                    case GlobalFeatureViewRequestStatus.CLOSED:
                        return True
                return False
            case GlobalFeatureViewRequestStatus.ACTIVE:
                match next_:
                    case GlobalFeatureViewRequestStatus.SUSPENDED | GlobalFeatureViewRequestStatus.CLOSED:
                        return True
                return False
            case GlobalFeatureViewRequestStatus.SUSPENDED:
                match next_:
                    case GlobalFeatureViewRequestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalFeatureViewRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global feature view request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'global feature view request'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.sample_rate - self.cost, 2)

    def copy(self) -> GlobalFeatureViewRequest:
        return GlobalFeatureViewRequest(
            code=self.code,
            name=self.name,
            locale=self.locale,
            sample_rate=self.sample_rate,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_global_feature_view_request(code: str, name: str) -> GlobalFeatureViewRequest:
    """Starts a global feature view request in status draft."""
    return GlobalFeatureViewRequest(
        code=code,
        name=name,
        locale="",
        sample_rate=0.0,
        cost=0.0,
        status=GlobalFeatureViewRequestStatus.DRAFT,
    )


class GlobalFeatureViewRequestRule(Protocol):
    """A rule a global feature view request must pass. Check returns its problems, or none."""

    def check(self, item: GlobalFeatureViewRequest) -> list[str]: ...


@dataclass
class GlobalFeatureViewRequestRequiredCodeRule:
    message: str

    def check(self, item: GlobalFeatureViewRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalFeatureViewRequestLocaleLengthRule:
    max_length: int

    def check(self, item: GlobalFeatureViewRequest) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalFeatureViewRequestAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: GlobalFeatureViewRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is below minimum"]
        return []


@dataclass
class GlobalFeatureViewRequestCodePrefixRule:
    prefix: str

    def check(self, item: GlobalFeatureViewRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalFeatureViewRequestSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: GlobalFeatureViewRequest) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalFeatureViewRequestValidator:
    """Runs every rule of a global feature view request."""

    rules: list[GlobalFeatureViewRequestRule]

    def validate(self, item: GlobalFeatureViewRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalFeatureViewRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalFeatureViewRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_feature_view_request_validator() -> GlobalFeatureViewRequestValidator:
    return GlobalFeatureViewRequestValidator(
        rules=[GlobalFeatureViewRequestRequiredCodeRule(message="global feature view request needs an entry"), GlobalFeatureViewRequestLocaleLengthRule(max_length=120), GlobalFeatureViewRequestAllowedLocaleRule(allowed=[]), GlobalFeatureViewRequestCodePrefixRule(prefix="X"), GlobalFeatureViewRequestSampleRateRangeRule(min=0.7, max=2367.7)],
    )


class GlobalFeatureViewRequestStore(Protocol):
    """Keeps global feature view requests by code."""

    def find(self, code: str) -> GlobalFeatureViewRequest | None: ...

    def save(self, item: GlobalFeatureViewRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalFeatureViewRequest]: ...


@dataclass
class MemoryGlobalFeatureViewRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalFeatureViewRequest]
    order: list[str]

    def find(self, code: str) -> GlobalFeatureViewRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalFeatureViewRequest) -> None:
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

    def list(self) -> list[GlobalFeatureViewRequest]:
        out: list[GlobalFeatureViewRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_feature_view_request_store() -> GlobalFeatureViewRequestStore:
    return MemoryGlobalFeatureViewRequestStore(items={}, order=[])


@dataclass
class CachedGlobalFeatureViewRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalFeatureViewRequestStore
    entries: dict[str, GlobalFeatureViewRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalFeatureViewRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalFeatureViewRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalFeatureViewRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalFeatureViewRequest]:
        return self.inner.list()


def new_cached_global_feature_view_request_store(
    inner: MemoryGlobalFeatureViewRequestStore,
    ttl: int,
    clock: Clock,
) -> GlobalFeatureViewRequestStore:
    return CachedGlobalFeatureViewRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalFeatureViewRequestQuery:
    """Selects global feature view requests. Empty fields match all."""

    locale: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalFeatureViewRequest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalFeatureViewRequest]) -> list[GlobalFeatureViewRequest]:
        matched: list[GlobalFeatureViewRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_feature_view_requests(
    store: GlobalFeatureViewRequestStore,
    query: GlobalFeatureViewRequestQuery,
) -> list[GlobalFeatureViewRequest]:
    return query.apply(store.list())


class GlobalFeatureViewRequestFactor(Protocol):
    """One step of the global feature view request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalFeatureViewRequest, value: float) -> float: ...


@dataclass
class FlaggedGlobalFeatureViewRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalFeatureViewRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentGlobalFeatureViewRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalFeatureViewRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGlobalFeatureViewRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalFeatureViewRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalFeatureViewRequestCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: GlobalFeatureViewRequest, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class MinimumGlobalFeatureViewRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalFeatureViewRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapGlobalFeatureViewRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalFeatureViewRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalFeatureViewRequestEngine:
    """Runs the global feature view request steps in order and keeps a trace of each."""

    steps: list[GlobalFeatureViewRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalFeatureViewRequest) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalFeatureViewRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_feature_view_request_engine(flags: Registry) -> GlobalFeatureViewRequestEngine:
    return GlobalFeatureViewRequestEngine(
        steps=[FlaggedGlobalFeatureViewRequestAdjuster(flags=flags, flag="global-feature-view-request-capped", percent=-1.4), PercentGlobalFeatureViewRequestAdjuster(percent=-23.3), TieredGlobalFeatureViewRequestAdjuster(bounds=[612.0, 6141.0, 8240.0, 8770.0], rates=[1.16, 0.89, 1.2, 0.99]), GlobalFeatureViewRequestCostOffsetAdjuster(weight=1.49), MinimumGlobalFeatureViewRequestAdjuster(minimum=26.8), CapGlobalFeatureViewRequestAdjuster(cap=49822.0)],
        trace=[],
        floor=1.5,
        ceiling=62211.2,
    )


@dataclass
class GlobalFeatureViewRequestReport:
    """Totals of global feature view requests by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_global_feature_view_request_report(
    title: str,
    items: list[GlobalFeatureViewRequest],
    clock: Clock,
) -> GlobalFeatureViewRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return GlobalFeatureViewRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalFeatureViewRequestCoordinator:
    """Moves global feature view requests through their life cycle and keeps a journal of what it did."""

    store: GlobalFeatureViewRequestStore
    validator: GlobalFeatureViewRequestValidator
    clock: Clock
    journal: list[str]
    engine: GlobalFeatureViewRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global feature view request {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalFeatureViewRequestStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global feature view request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalFeatureViewRequestStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global feature view request {code} not found")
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


def new_global_feature_view_request_coordinator(
    store: GlobalFeatureViewRequestStore,
    clock: Clock,
    flags: Registry,
) -> GlobalFeatureViewRequestCoordinator:
    return GlobalFeatureViewRequestCoordinator(
        store=store,
        validator=default_global_feature_view_request_validator(),
        clock=clock,
        journal=[],
        engine=default_global_feature_view_request_engine(flags),
    )


def global_feature_view_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74136.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74136.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_global_feature_view_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-feature-view-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def global_feature_view_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.08
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_evaluation_entries_for_request(items: list[EvaluationEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_global_feature_view_requests_from_entry(items: list[EvaluationEntry]) -> list[GlobalFeatureViewRequest]:
    out: list[GlobalFeatureViewRequest] = []
    for item in items:
        derived = new_global_feature_view_request(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def settle_global_feature_view_request(item: GlobalFeatureViewRequest) -> float:
    return batched_evaluation_forecast_weight(8, True)
