"""Adaptive schema requests: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveSchemaRequestStatus(StrEnum):
    """Where a adaptive schema request is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveSchemaRequest:
    """A adaptive schema request. Its code is unique within a tenant."""

    code: str
    title: str
    window_days: int
    rate: float
    budget: float
    drift: float
    watermark: int
    status: AdaptiveSchemaRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveSchemaRequestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveSchemaRequestStatus) -> bool:
        match self.status:
            case AdaptiveSchemaRequestStatus.CREATED:
                match next_:
                    case AdaptiveSchemaRequestStatus.VALIDATED:
                        return True
                return False
            case AdaptiveSchemaRequestStatus.VALIDATED:
                match next_:
                    case AdaptiveSchemaRequestStatus.PUBLISHED:
                        return True
                return False
            case AdaptiveSchemaRequestStatus.PUBLISHED:
                match next_:
                    case AdaptiveSchemaRequestStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveSchemaRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive schema request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_value(self) -> float:
        return round(self.budget * float(self.window_days), 2)

    def copy(self) -> AdaptiveSchemaRequest:
        return AdaptiveSchemaRequest(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            rate=self.rate,
            budget=self.budget,
            drift=self.drift,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_schema_request(code: str, title: str) -> AdaptiveSchemaRequest:
    """Starts a adaptive schema request in status created."""
    return AdaptiveSchemaRequest(
        code=code,
        title=title,
        window_days=0,
        rate=0.0,
        budget=0.0,
        drift=0.0,
        watermark=0,
        status=AdaptiveSchemaRequestStatus.CREATED,
    )


class AdaptiveSchemaRequestRule(Protocol):
    """A rule a adaptive schema request must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveSchemaRequest) -> list[str]: ...


@dataclass
class AdaptiveSchemaRequestRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveSchemaRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveSchemaRequestTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveSchemaRequest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveSchemaRequestRateRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveSchemaRequest) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveSchemaRequestBudgetRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveSchemaRequest) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveSchemaRequestDriftRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveSchemaRequest) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveSchemaRequestValidator:
    """Runs every rule of a adaptive schema request."""

    rules: list[AdaptiveSchemaRequestRule]

    def validate(self, item: AdaptiveSchemaRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveSchemaRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveSchemaRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_schema_request_validator() -> AdaptiveSchemaRequestValidator:
    return AdaptiveSchemaRequestValidator(
        rules=[AdaptiveSchemaRequestRequiredCodeRule(message="adaptive schema request needs an entry"), AdaptiveSchemaRequestTitleLengthRule(max_length=80), AdaptiveSchemaRequestRateRangeRule(min=8.4, max=2398.1), AdaptiveSchemaRequestBudgetRangeRule(min=9.6, max=4417.3), AdaptiveSchemaRequestDriftRangeRule(min=7.9, max=1397.1)],
    )


class AdaptiveSchemaRequestStore(Protocol):
    """Keeps adaptive schema requests by code."""

    def find(self, code: str) -> AdaptiveSchemaRequest | None: ...

    def save(self, item: AdaptiveSchemaRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveSchemaRequest]: ...


@dataclass
class MemoryAdaptiveSchemaRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveSchemaRequest]
    order: list[str]

    def find(self, code: str) -> AdaptiveSchemaRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveSchemaRequest) -> None:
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

    def list(self) -> list[AdaptiveSchemaRequest]:
        out: list[AdaptiveSchemaRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_schema_request_store() -> AdaptiveSchemaRequestStore:
    return MemoryAdaptiveSchemaRequestStore(items={}, order=[])


@dataclass
class CachedAdaptiveSchemaRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveSchemaRequestStore
    entries: dict[str, AdaptiveSchemaRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveSchemaRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveSchemaRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveSchemaRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveSchemaRequest]:
        return self.inner.list()


def new_cached_adaptive_schema_request_store(
    inner: MemoryAdaptiveSchemaRequestStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveSchemaRequestStore:
    return CachedAdaptiveSchemaRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveSchemaRequestQuery:
    """Selects adaptive schema requests. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveSchemaRequest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveSchemaRequest]) -> list[AdaptiveSchemaRequest]:
        matched: list[AdaptiveSchemaRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_schema_requests(
    store: AdaptiveSchemaRequestStore,
    query: AdaptiveSchemaRequestQuery,
) -> list[AdaptiveSchemaRequest]:
    return query.apply(store.list())


class AdaptiveSchemaRequestStep(Protocol):
    """One step of the adaptive schema request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveSchemaRequest, value: float) -> float: ...


@dataclass
class PercentAdaptiveSchemaRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveSchemaRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAdaptiveSchemaRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveSchemaRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedAdaptiveSchemaRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveSchemaRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAdaptiveSchemaRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveSchemaRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumAdaptiveSchemaRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveSchemaRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveSchemaRequestEngine:
    """Runs the adaptive schema request steps in order and keeps a trace of each."""

    steps: list[AdaptiveSchemaRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveSchemaRequest) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveSchemaRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_schema_request_engine(flags: Registry) -> AdaptiveSchemaRequestEngine:
    return AdaptiveSchemaRequestEngine(
        steps=[PercentAdaptiveSchemaRequestAdjuster(percent=-13.2), CapAdaptiveSchemaRequestAdjuster(cap=48573.0), FlaggedAdaptiveSchemaRequestAdjuster(flags=flags, flag="adaptive-schema-request-rolling", percent=9.3), RoundingAdaptiveSchemaRequestAdjuster(step=0.25), MinimumAdaptiveSchemaRequestAdjuster(minimum=3.2)],
        trace=[],
        floor=3.4,
        ceiling=37433.0,
    )


@dataclass
class AdaptiveSchemaRequestView:
    """How screens and exports show a adaptive schema request."""

    code: str
    title: str
    window_days: str
    rate: str
    budget_text: str
    drift: str
    watermark: str
    status_label: str


def to_adaptive_schema_request_view(item: AdaptiveSchemaRequest) -> AdaptiveSchemaRequestView:
    return AdaptiveSchemaRequestView(
        code=truncate(item.code, 120),
        title=truncate(item.title, 120),
        window_days=str(item.window_days),
        rate=format(item.rate, ".2f"),
        budget_text=format(item.budget, ".2f"),
        drift=format(item.drift, ".2f"),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_schema_request_views(items: list[AdaptiveSchemaRequest]) -> list[AdaptiveSchemaRequestView]:
    views: list[AdaptiveSchemaRequestView] = []
    for item in items:
        views.append(to_adaptive_schema_request_view(item))
    return views


def sum_adaptive_schema_request_view(view: AdaptiveSchemaRequestView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_rate = float(view.rate)
    parsed_budget = float(view.budget_text)
    return float(parsed_window_days) + parsed_rate + parsed_budget


@dataclass
class AdaptiveSchemaRequestReport:
    """Totals of adaptive schema requests by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_adaptive_schema_request_report(
    title: str,
    items: list[AdaptiveSchemaRequest],
    clock: Clock,
) -> AdaptiveSchemaRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveSchemaRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveSchemaRequestCoordinator:
    """Moves adaptive schema requests through their life cycle and keeps a journal of what it did."""

    store: AdaptiveSchemaRequestStore
    validator: AdaptiveSchemaRequestValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveSchemaRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive schema request {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveSchemaRequestStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive schema request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveSchemaRequestStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive schema request {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_adaptive_schema_request_coordinator(
    store: AdaptiveSchemaRequestStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveSchemaRequestCoordinator:
    return AdaptiveSchemaRequestCoordinator(
        store=store,
        validator=default_adaptive_schema_request_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_schema_request_engine(flags),
    )


def adaptive_schema_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def adaptive_schema_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.89
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_schema_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 52558.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 52558.0:
            break
        spent += amount
        accepted += 1
    return accepted
