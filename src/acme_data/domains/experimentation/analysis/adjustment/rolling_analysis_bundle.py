"""Rolling analysis bundles: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingAnalysisBundleStatus(StrEnum):
    """Where a rolling analysis bundle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingAnalysisBundle:
    """A rolling analysis bundle as the analysis team keeps it."""

    code: str
    name: str
    cost: float
    budget: float
    tags: list[str]
    margin: float
    job_id: str
    drift: float
    ends_at: int
    country: str
    starts_at: int
    status: RollingAnalysisBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingAnalysisBundleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingAnalysisBundleStatus) -> bool:
        match self.status:
            case RollingAnalysisBundleStatus.CREATED:
                return next_ == RollingAnalysisBundleStatus.VALIDATED or next_ == RollingAnalysisBundleStatus.RETIRED
            case RollingAnalysisBundleStatus.VALIDATED:
                return next_ == RollingAnalysisBundleStatus.PUBLISHED
            case RollingAnalysisBundleStatus.PUBLISHED:
                return next_ == RollingAnalysisBundleStatus.RETIRED
        return False

    def move_to(self, next_: RollingAnalysisBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling analysis bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'rolling analysis bundle'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_load(self) -> float:
        return round(float(self.starts_at) + self.budget, 2)

    def copy(self) -> RollingAnalysisBundle:
        return RollingAnalysisBundle(
            code=self.code,
            name=self.name,
            cost=self.cost,
            budget=self.budget,
            tags=self.tags,
            margin=self.margin,
            job_id=self.job_id,
            drift=self.drift,
            ends_at=self.ends_at,
            country=self.country,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_rolling_analysis_bundle(code: str, name: str) -> RollingAnalysisBundle:
    """Starts a rolling analysis bundle in status created."""
    return RollingAnalysisBundle(
        code=code,
        name=name,
        cost=0.0,
        budget=0.0,
        tags=[],
        margin=0.0,
        job_id="",
        drift=0.0,
        ends_at=0,
        country="",
        starts_at=0,
        status=RollingAnalysisBundleStatus.CREATED,
    )


class RollingAnalysisBundleRule(Protocol):
    """A rule a rolling analysis bundle must pass. Check returns its problems, or none."""

    def check(self, item: RollingAnalysisBundle) -> list[str]: ...


@dataclass
class RollingAnalysisBundleCodeLengthRule:
    max_length: int

    def check(self, item: RollingAnalysisBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingAnalysisBundleMarginRangeRule:
    min: float
    max: float

    def check(self, item: RollingAnalysisBundle) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingAnalysisBundleWindowRule:
    max_span: int

    def check(self, item: RollingAnalysisBundle) -> list[str]:
        if item.starts_at > item.ends_at:
            return ["starts at is after ends at"]
        if self.max_span > 0 and item.ends_at - item.starts_at > self.max_span:
            return [f"spans more than {self.max_span} seconds"]
        return []


@dataclass
class RollingAnalysisBundleJobIdLengthRule:
    max_length: int

    def check(self, item: RollingAnalysisBundle) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingAnalysisBundleCostRangeRule:
    min: float
    max: float

    def check(self, item: RollingAnalysisBundle) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class RollingAnalysisBundleValidator:
    """Runs every rule of a rolling analysis bundle."""

    rules: list[RollingAnalysisBundleRule]

    def validate(self, item: RollingAnalysisBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingAnalysisBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingAnalysisBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_analysis_bundle_validator() -> RollingAnalysisBundleValidator:
    return RollingAnalysisBundleValidator(
        rules=[RollingAnalysisBundleCodeLengthRule(max_length=16), RollingAnalysisBundleMarginRangeRule(min=6.3, max=1536.3), RollingAnalysisBundleWindowRule(max_span=16), RollingAnalysisBundleJobIdLengthRule(max_length=64), RollingAnalysisBundleCostRangeRule(min=1.9, max=2027.1)],
    )


class RollingAnalysisBundleStore(Protocol):
    """Keeps rolling analysis bundles by code."""

    def find(self, code: str) -> RollingAnalysisBundle | None: ...

    def save(self, item: RollingAnalysisBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingAnalysisBundle]: ...


@dataclass
class MemoryRollingAnalysisBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingAnalysisBundle]
    order: list[str]

    def find(self, code: str) -> RollingAnalysisBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingAnalysisBundle) -> None:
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

    def list(self) -> list[RollingAnalysisBundle]:
        out: list[RollingAnalysisBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_analysis_bundle_store() -> RollingAnalysisBundleStore:
    return MemoryRollingAnalysisBundleStore(items={}, order=[])


@dataclass
class CachedRollingAnalysisBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingAnalysisBundleStore
    entries: dict[str, RollingAnalysisBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingAnalysisBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingAnalysisBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingAnalysisBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingAnalysisBundle]:
        return self.inner.list()


def new_cached_rolling_analysis_bundle_store(
    inner: MemoryRollingAnalysisBundleStore,
    ttl: int,
    clock: Clock,
) -> RollingAnalysisBundleStore:
    return CachedRollingAnalysisBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingAnalysisBundleQuery:
    """Selects rolling analysis bundles. Empty fields match all."""

    country: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingAnalysisBundle) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingAnalysisBundle]) -> list[RollingAnalysisBundle]:
        matched: list[RollingAnalysisBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_analysis_bundles(
    store: RollingAnalysisBundleStore,
    query: RollingAnalysisBundleQuery,
) -> list[RollingAnalysisBundle]:
    return query.apply(store.list())


class RollingAnalysisBundleModifier(Protocol):
    """One step of the rolling analysis bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingAnalysisBundle, value: float) -> float: ...


@dataclass
class RollingAnalysisBundleMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: RollingAnalysisBundle, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class MinimumRollingAnalysisBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingAnalysisBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedRollingAnalysisBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingAnalysisBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingAnalysisBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingAnalysisBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingAnalysisBundleEngine:
    """Runs the rolling analysis bundle steps in order and keeps a trace of each."""

    steps: list[RollingAnalysisBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingAnalysisBundle) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingAnalysisBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_analysis_bundle_engine(flags: Registry) -> RollingAnalysisBundleEngine:
    return RollingAnalysisBundleEngine(
        steps=[RollingAnalysisBundleMarginOffsetAdjuster(weight=0.94), MinimumRollingAnalysisBundleAdjuster(minimum=2.5), FlaggedRollingAnalysisBundleAdjuster(flags=flags, flag="rolling-analysis-bundle-weighted", percent=9.6), RoundingRollingAnalysisBundleAdjuster(step=0.1)],
        trace=[],
        floor=2.6,
        ceiling=62864.4,
    )


@dataclass
class RollingAnalysisBundleView:
    """How screens and exports show a rolling analysis bundle."""

    code: str
    name: str
    cost_text: str
    budget_text: str
    margin_text: str
    job_id: str
    drift: str
    ends_at: str
    country_text: str
    starts_at: str
    status_label: str


def to_rolling_analysis_bundle_view(item: RollingAnalysisBundle) -> RollingAnalysisBundleView:
    return RollingAnalysisBundleView(
        code=truncate(item.code, 120),
        name=item.name,
        cost_text=format(item.cost, ".2f"),
        budget_text=format(item.budget, ".2f"),
        margin_text=format(item.margin, ".2f"),
        job_id=truncate(item.job_id, 120),
        drift=format(item.drift, ".2f"),
        ends_at=str(item.ends_at),
        country_text=item.country,
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_analysis_bundle_views(items: list[RollingAnalysisBundle]) -> list[RollingAnalysisBundleView]:
    views: list[RollingAnalysisBundleView] = []
    for item in items:
        views.append(to_rolling_analysis_bundle_view(item))
    return views


def sum_rolling_analysis_bundle_view(view: RollingAnalysisBundleView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_budget = float(view.budget_text)
    parsed_margin = float(view.margin_text)
    return parsed_cost + parsed_budget + parsed_margin


@dataclass
class RollingAnalysisBundleReport:
    """Totals of rolling analysis bundles by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_rolling_analysis_bundle_report(
    title: str,
    items: list[RollingAnalysisBundle],
    clock: Clock,
) -> RollingAnalysisBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return RollingAnalysisBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingAnalysisBundleService:
    """Moves rolling analysis bundles through their life cycle and keeps a journal of what it did."""

    store: RollingAnalysisBundleStore
    validator: RollingAnalysisBundleValidator
    clock: Clock
    journal: list[str]
    engine: RollingAnalysisBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling analysis bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingAnalysisBundleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling analysis bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingAnalysisBundleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling analysis bundle {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rolling_analysis_bundle_service(
    store: RollingAnalysisBundleStore,
    clock: Clock,
    flags: Registry,
) -> RollingAnalysisBundleService:
    return RollingAnalysisBundleService(
        store=store,
        validator=default_rolling_analysis_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_analysis_bundle_engine(flags),
    )


def rolling_analysis_bundle_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_rolling_analysis_bundle(score: float) -> str:
    """Names the band a rolling analysis bundle score falls in."""
    if score < 35.7:
        return "critical"
    if score < 85.7:
        return "ok"
    if score < 85.8:
        return "minimal"
    if score < 91.4:
        return "medium"
    return "elevated"


def rolling_analysis_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87515.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87515.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_analysis_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
