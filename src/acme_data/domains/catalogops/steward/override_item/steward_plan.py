"""Steward plans: the record, its validation rules, stores, calculation, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StewardPlanStatus(StrEnum):
    """Where a steward plan is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StewardPlan:
    """The record of a steward plan and its current status."""

    code: str
    title: str
    locale: str
    visible: bool
    drift: float
    score: float
    job_id: str
    null_ratio: float
    feature_name: str
    status: StewardPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardPlanStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StewardPlanStatus) -> bool:
        match self.status:
            case StewardPlanStatus.CREATED:
                match next_:
                    case StewardPlanStatus.VALIDATED:
                        return True
                return False
            case StewardPlanStatus.VALIDATED:
                return next_ == StewardPlanStatus.PUBLISHED or next_ == StewardPlanStatus.RETIRED
            case StewardPlanStatus.PUBLISHED:
                match next_:
                    case StewardPlanStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StewardPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_exposure(self) -> float:
        return round(self.null_ratio + self.score, 2)

    def copy(self) -> StewardPlan:
        return StewardPlan(
            code=self.code,
            title=self.title,
            locale=self.locale,
            visible=self.visible,
            drift=self.drift,
            score=self.score,
            job_id=self.job_id,
            null_ratio=self.null_ratio,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_steward_plan(code: str, title: str) -> StewardPlan:
    """Starts a steward plan in status created."""
    return StewardPlan(
        code=code,
        title=title,
        locale="",
        visible=False,
        drift=0.0,
        score=0.0,
        job_id="",
        null_ratio=0.0,
        feature_name="",
        status=StewardPlanStatus.CREATED,
    )


class StewardPlanRule(Protocol):
    """A rule a steward plan must pass. Check returns its problems, or none."""

    def check(self, item: StewardPlan) -> list[str]: ...


@dataclass
class StewardPlanScoreRangeRule:
    min: float
    max: float

    def check(self, item: StewardPlan) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StewardPlanCodePrefixRule:
    prefix: str

    def check(self, item: StewardPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StewardPlanNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: StewardPlan) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StewardPlanValidator:
    """Runs every rule of a steward plan."""

    rules: list[StewardPlanRule]

    def validate(self, item: StewardPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StewardPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_plan_validator() -> StewardPlanValidator:
    return StewardPlanValidator(
        rules=[StewardPlanScoreRangeRule(min=5.2, max=1425.6), StewardPlanCodePrefixRule(prefix="OPS"), StewardPlanNullRatioRangeRule(min=4.1, max=2674.3)],
    )


class StewardPlanStore(Protocol):
    """Keeps steward plans by code."""

    def find(self, code: str) -> StewardPlan | None: ...

    def save(self, item: StewardPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardPlan]: ...


@dataclass
class MemoryStewardPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardPlan]
    order: list[str]

    def find(self, code: str) -> StewardPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardPlan) -> None:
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

    def list(self) -> list[StewardPlan]:
        out: list[StewardPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_plan_store() -> StewardPlanStore:
    return MemoryStewardPlanStore(items={}, order=[])


@dataclass
class CachedStewardPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardPlanStore
    entries: dict[str, StewardPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardPlan]:
        return self.inner.list()


def new_cached_steward_plan_store(inner: MemoryStewardPlanStore, ttl: int, clock: Clock) -> StewardPlanStore:
    return CachedStewardPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardPlanQuery:
    """Selects steward plans. Empty fields match all."""

    locale: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: StewardPlan) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardPlan]) -> list[StewardPlan]:
        matched: list[StewardPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_plans(store: StewardPlanStore, query: StewardPlanQuery) -> list[StewardPlan]:
    return query.apply(store.list())


class StewardPlanModifier(Protocol):
    """One step of the steward plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardPlan, value: float) -> float: ...


@dataclass
class StewardPlanDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: StewardPlan, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class LocaleStewardPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: StewardPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredStewardPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StewardPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StewardPlanEngine:
    """Runs the steward plan steps in order and keeps a trace of each."""

    steps: list[StewardPlanModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StewardPlan) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[StewardPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_steward_plan_engine() -> StewardPlanEngine:
    return StewardPlanEngine(
        steps=[StewardPlanDriftOffsetAdjuster(weight=0.27), LocaleStewardPlanAdjuster(factors={"east": 0.83}), TieredStewardPlanAdjuster(bounds=[3769.0, 5621.0, 5943.0], rates=[1.18, 1.07, 0.99])],
        trace=[],
        floor=2.4,
        ceiling=82472.4,
    )


@dataclass
class StewardPlanView:
    """How screens and exports show a steward plan."""

    code: str
    title_text: str
    locale: str
    visible: str
    drift: str
    score: str
    job_id: str
    null_ratio: str
    feature_name_text: str
    status_label: str


def to_steward_plan_view(item: StewardPlan) -> StewardPlanView:
    return StewardPlanView(
        code=item.code,
        title_text=item.title,
        locale=item.locale,
        visible=f"{item.visible}",
        drift=format(item.drift, ".2f"),
        score=format(item.score, ".2f"),
        job_id=truncate(item.job_id, 120),
        null_ratio=format(item.null_ratio, ".2f"),
        feature_name_text=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_steward_plan_views(items: list[StewardPlan]) -> list[StewardPlanView]:
    views: list[StewardPlanView] = []
    for item in items:
        views.append(to_steward_plan_view(item))
    return views


def sum_steward_plan_view(view: StewardPlanView) -> float:
    parsed_drift = float(view.drift)
    parsed_score = float(view.score)
    parsed_null_ratio = float(view.null_ratio)
    return parsed_drift + parsed_score + parsed_null_ratio


@dataclass
class StewardPlanReport:
    """Totals of steward plans by locale."""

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


def build_steward_plan_report(title: str, items: list[StewardPlan], clock: Clock) -> StewardPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return StewardPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StewardPlanService:
    """Moves steward plans through their life cycle and keeps a journal of what it did."""

    store: StewardPlanStore
    validator: StewardPlanValidator
    clock: Clock
    journal: list[str]
    engine: StewardPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(StewardPlanStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StewardPlanStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward plan {code} not found")
        result = self.engine.run(item)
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


def new_steward_plan_service(store: StewardPlanStore, clock: Clock) -> StewardPlanService:
    return StewardPlanService(
        store=store,
        validator=default_steward_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_steward_plan_engine(),
    )


def steward_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.74
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_steward_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("steward-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_steward_plan(score: float) -> str:
    """Names the band a steward plan score falls in."""
    if score < 37.0:
        return "medium"
    if score < 65.7:
        return "minimal"
    return "watch"


def steward_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
