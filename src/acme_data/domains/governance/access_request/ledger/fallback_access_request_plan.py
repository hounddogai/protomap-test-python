"""Fallback access request plans: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackAccessRequestPlanStatus(StrEnum):
    """Where a fallback access request plan is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackAccessRequestPlan:
    """The record of a fallback access request plan and its current status."""

    code: str
    name: str
    retries: int
    window_days: int
    timezone: str
    feature_name: str
    version: int
    drift: float
    column: str
    label: str
    status: FallbackAccessRequestPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackAccessRequestPlanStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackAccessRequestPlanStatus) -> bool:
        match self.status:
            case FallbackAccessRequestPlanStatus.REQUESTED:
                return next_ == FallbackAccessRequestPlanStatus.EXPIRED
            case FallbackAccessRequestPlanStatus.GRANTED:
                match next_:
                    case FallbackAccessRequestPlanStatus.REVOKED | FallbackAccessRequestPlanStatus.EXPIRED:
                        return True
                return False
            case FallbackAccessRequestPlanStatus.REVOKED:
                return next_ == FallbackAccessRequestPlanStatus.EXPIRED
        return False

    def move_to(self, next_: FallbackAccessRequestPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback access request plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_exposure(self) -> float:
        return round(float(self.retries) - float(self.version), 2)

    def copy(self) -> FallbackAccessRequestPlan:
        return FallbackAccessRequestPlan(
            code=self.code,
            name=self.name,
            retries=self.retries,
            window_days=self.window_days,
            timezone=self.timezone,
            feature_name=self.feature_name,
            version=self.version,
            drift=self.drift,
            column=self.column,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_access_request_plan(code: str, name: str) -> FallbackAccessRequestPlan:
    """Starts a fallback access request plan in status requested."""
    return FallbackAccessRequestPlan(
        code=code,
        name=name,
        retries=0,
        window_days=0,
        timezone="",
        feature_name="",
        version=0,
        drift=0.0,
        column="",
        label="",
        status=FallbackAccessRequestPlanStatus.REQUESTED,
    )


class FallbackAccessRequestPlanRule(Protocol):
    """A rule a fallback access request plan must pass. Check returns its problems, or none."""

    def check(self, item: FallbackAccessRequestPlan) -> list[str]: ...


@dataclass
class FallbackAccessRequestPlanDriftRangeRule:
    min: float
    max: float

    def check(self, item: FallbackAccessRequestPlan) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class FallbackAccessRequestPlanRequiredCodeRule:
    message: str

    def check(self, item: FallbackAccessRequestPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackAccessRequestPlanRetriesRangeRule:
    min: int
    max: int

    def check(self, item: FallbackAccessRequestPlan) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackAccessRequestPlanVersionRangeRule:
    min: int
    max: int

    def check(self, item: FallbackAccessRequestPlan) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackAccessRequestPlanValidator:
    """Runs every rule of a fallback access request plan."""

    rules: list[FallbackAccessRequestPlanRule]

    def validate(self, item: FallbackAccessRequestPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackAccessRequestPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackAccessRequestPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_access_request_plan_validator() -> FallbackAccessRequestPlanValidator:
    return FallbackAccessRequestPlanValidator(
        rules=[FallbackAccessRequestPlanDriftRangeRule(min=6.7, max=1848.7), FallbackAccessRequestPlanRequiredCodeRule(message="fallback access request plan needs a value"), FallbackAccessRequestPlanRetriesRangeRule(min=16, max=80), FallbackAccessRequestPlanVersionRangeRule(min=255, max=1000)],
    )


class FallbackAccessRequestPlanStore(Protocol):
    """Keeps fallback access request plans by code."""

    def find(self, code: str) -> FallbackAccessRequestPlan | None: ...

    def save(self, item: FallbackAccessRequestPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackAccessRequestPlan]: ...


@dataclass
class MemoryFallbackAccessRequestPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackAccessRequestPlan]
    order: list[str]

    def find(self, code: str) -> FallbackAccessRequestPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackAccessRequestPlan) -> None:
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

    def list(self) -> list[FallbackAccessRequestPlan]:
        out: list[FallbackAccessRequestPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_access_request_plan_store() -> FallbackAccessRequestPlanStore:
    return MemoryFallbackAccessRequestPlanStore(items={}, order=[])


@dataclass
class CachedFallbackAccessRequestPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackAccessRequestPlanStore
    entries: dict[str, FallbackAccessRequestPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackAccessRequestPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackAccessRequestPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackAccessRequestPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackAccessRequestPlan]:
        return self.inner.list()


def new_cached_fallback_access_request_plan_store(
    inner: MemoryFallbackAccessRequestPlanStore,
    ttl: int,
    clock: Clock,
) -> FallbackAccessRequestPlanStore:
    return CachedFallbackAccessRequestPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackAccessRequestPlanQuery:
    """Selects fallback access request plans. Empty fields match all."""

    name: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackAccessRequestPlan) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackAccessRequestPlan]) -> list[FallbackAccessRequestPlan]:
        matched: list[FallbackAccessRequestPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_access_request_plans(
    store: FallbackAccessRequestPlanStore,
    query: FallbackAccessRequestPlanQuery,
) -> list[FallbackAccessRequestPlan]:
    return query.apply(store.list())


class FallbackAccessRequestPlanFactor(Protocol):
    """One step of the fallback access request plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackAccessRequestPlan, value: float) -> float: ...


@dataclass
class TieredFallbackAccessRequestPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackAccessRequestPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentFallbackAccessRequestPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackAccessRequestPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedFallbackAccessRequestPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackAccessRequestPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumFallbackAccessRequestPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackAccessRequestPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapFallbackAccessRequestPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackAccessRequestPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingFallbackAccessRequestPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackAccessRequestPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackAccessRequestPlanEngine:
    """Runs the fallback access request plan steps in order and keeps a trace of each."""

    steps: list[FallbackAccessRequestPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackAccessRequestPlan) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[FallbackAccessRequestPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_access_request_plan_engine(flags: Registry) -> FallbackAccessRequestPlanEngine:
    return FallbackAccessRequestPlanEngine(
        steps=[TieredFallbackAccessRequestPlanAdjuster(bounds=[5209.0, 8304.0], rates=[0.91, 1.08]), PercentFallbackAccessRequestPlanAdjuster(percent=3.9), FlaggedFallbackAccessRequestPlanAdjuster(flags=flags, flag="fallback-access-request-plan-weighted", percent=9.6), MinimumFallbackAccessRequestPlanAdjuster(minimum=48.6), CapFallbackAccessRequestPlanAdjuster(cap=47448.0), RoundingFallbackAccessRequestPlanAdjuster(step=0.5)],
        trace=[],
        floor=0.2,
        ceiling=8792.9,
    )


@dataclass
class FallbackAccessRequestPlanView:
    """How screens and exports show a fallback access request plan."""

    code_text: str
    name: str
    retries: str
    window_days: str
    timezone_text: str
    feature_name: str
    version_text: str
    drift: str
    column: str
    label: str
    status_label: str


def to_fallback_access_request_plan_view(item: FallbackAccessRequestPlan) -> FallbackAccessRequestPlanView:
    return FallbackAccessRequestPlanView(
        code_text=truncate(item.code, 64),
        name=item.name,
        retries=str(item.retries),
        window_days=str(item.window_days),
        timezone_text=item.timezone,
        feature_name=item.feature_name,
        version_text=str(item.version),
        drift=format(item.drift, ".2f"),
        column=item.column,
        label=item.label,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_access_request_plan_views(
    items: list[FallbackAccessRequestPlan],
) -> list[FallbackAccessRequestPlanView]:
    views: list[FallbackAccessRequestPlanView] = []
    for item in items:
        views.append(to_fallback_access_request_plan_view(item))
    return views


def sum_fallback_access_request_plan_view(view: FallbackAccessRequestPlanView) -> float:
    parsed_retries = int(view.retries)
    parsed_window_days = int(view.window_days)
    parsed_version = int(view.version_text)
    return float(parsed_retries) + float(parsed_window_days) + float(parsed_version)


@dataclass
class FallbackAccessRequestPlanReport:
    """Totals of fallback access request plans by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_fallback_access_request_plan_report(
    title: str,
    items: list[FallbackAccessRequestPlan],
    clock: Clock,
) -> FallbackAccessRequestPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return FallbackAccessRequestPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackAccessRequestPlanCoordinator:
    """Moves fallback access request plans through their life cycle and keeps a journal of what it did."""

    store: FallbackAccessRequestPlanStore
    validator: FallbackAccessRequestPlanValidator
    clock: Clock
    journal: list[str]
    engine: FallbackAccessRequestPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback access request plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackAccessRequestPlanStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback access request plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackAccessRequestPlanStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback access request plan {code} not found")
        result = self.engine.run(item)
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


def new_fallback_access_request_plan_coordinator(
    store: FallbackAccessRequestPlanStore,
    clock: Clock,
    flags: Registry,
) -> FallbackAccessRequestPlanCoordinator:
    return FallbackAccessRequestPlanCoordinator(
        store=store,
        validator=default_fallback_access_request_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_access_request_plan_engine(flags),
    )


def classify_fallback_access_request_plan(score: float) -> str:
    """Names the band a fallback access request plan score falls in."""
    if score < 14.1:
        return "low"
    if score < 32.1:
        return "high"
    if score < 35.1:
        return "watch"
    if score < 41.8:
        return "medium"
    return "critical"


def probe_fallback_access_request_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-access-request-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_access_request_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def fallback_access_request_plan_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
