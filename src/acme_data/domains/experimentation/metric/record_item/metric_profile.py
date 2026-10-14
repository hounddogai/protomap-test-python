"""Metric profiles: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.regional_analysis_manifest.regional_analysis_draft import (
    RegionalAnalysisDraft,
    regional_analysis_draft_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MetricProfileStatus(StrEnum):
    """Where a metric profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MetricProfile:
    """A metric profile as the metric team keeps it."""

    code: str
    name: str
    amount: float
    ratio: float
    feature_name: str
    attributes: dict[str, str]
    budget: float
    region: str
    sequence: int
    status: MetricProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MetricProfileStatus) -> bool:
        match self.status:
            case MetricProfileStatus.PROPOSED:
                match next_:
                    case MetricProfileStatus.WITHDRAWN:
                        return True
                return False
            case MetricProfileStatus.APPROVED:
                match next_:
                    case MetricProfileStatus.REJECTED:
                        return True
                return False
            case MetricProfileStatus.REJECTED:
                match next_:
                    case MetricProfileStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: MetricProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'metric profile'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(self.ratio * float(self.sequence), 2)

    def copy(self) -> MetricProfile:
        return MetricProfile(
            code=self.code,
            name=self.name,
            amount=self.amount,
            ratio=self.ratio,
            feature_name=self.feature_name,
            attributes=self.attributes,
            budget=self.budget,
            region=self.region,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_metric_profile(code: str, name: str) -> MetricProfile:
    """Starts a metric profile in status proposed."""
    return MetricProfile(
        code=code,
        name=name,
        amount=0.0,
        ratio=0.0,
        feature_name="",
        attributes={},
        budget=0.0,
        region="",
        sequence=0,
        status=MetricProfileStatus.PROPOSED,
    )


class MetricProfileRule(Protocol):
    """A rule a metric profile must pass. Check returns its problems, or none."""

    def check(self, item: MetricProfile) -> list[str]: ...


@dataclass
class MetricProfileNameLengthRule:
    max_length: int

    def check(self, item: MetricProfile) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricProfileSequenceRangeRule:
    min: int
    max: int

    def check(self, item: MetricProfile) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MetricProfileCodeLengthRule:
    max_length: int

    def check(self, item: MetricProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricProfileRequiredCodeRule:
    message: str

    def check(self, item: MetricProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricProfileRatioRangeRule:
    min: float
    max: float

    def check(self, item: MetricProfile) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class MetricProfileValidator:
    """Runs every rule of a metric profile."""

    rules: list[MetricProfileRule]

    def validate(self, item: MetricProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MetricProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_profile_validator() -> MetricProfileValidator:
    return MetricProfileValidator(
        rules=[MetricProfileNameLengthRule(max_length=32), MetricProfileSequenceRangeRule(min=120, max=1000), MetricProfileCodeLengthRule(max_length=1000), MetricProfileRequiredCodeRule(message="metric profile needs an entry"), MetricProfileRatioRangeRule(min=7.3, max=294.3)],
    )


class MetricProfileStore(Protocol):
    """Keeps metric profiles by code."""

    def find(self, code: str) -> MetricProfile | None: ...

    def save(self, item: MetricProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricProfile]: ...


@dataclass
class MemoryMetricProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricProfile]
    order: list[str]

    def find(self, code: str) -> MetricProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricProfile) -> None:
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

    def list(self) -> list[MetricProfile]:
        out: list[MetricProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_profile_store() -> MetricProfileStore:
    return MemoryMetricProfileStore(items={}, order=[])


@dataclass
class CachedMetricProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricProfileStore
    entries: dict[str, MetricProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricProfile]:
        return self.inner.list()


def new_cached_metric_profile_store(inner: MemoryMetricProfileStore, ttl: int, clock: Clock) -> MetricProfileStore:
    return CachedMetricProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricProfileQuery:
    """Selects metric profiles. Empty fields match all."""

    region: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: MetricProfile) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricProfile]) -> list[MetricProfile]:
        matched: list[MetricProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_profiles(store: MetricProfileStore, query: MetricProfileQuery) -> list[MetricProfile]:
    return query.apply(store.list())


class MetricProfileFactor(Protocol):
    """One step of the metric profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricProfile, value: float) -> float: ...


@dataclass
class FlaggedMetricProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MetricProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapMetricProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MetricProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentMetricProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MetricProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingMetricProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MetricProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredMetricProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MetricProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionMetricProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: MetricProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MetricProfileEngine:
    """Runs the metric profile steps in order and keeps a trace of each."""

    steps: list[MetricProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: MetricProfile) -> float:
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

    def evaluate_all(self, items: list[MetricProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_metric_profile_engine(flags: Registry) -> MetricProfileEngine:
    return MetricProfileEngine(
        steps=[FlaggedMetricProfileAdjuster(flags=flags, flag="metric-profile-fallback", percent=-0.2), CapMetricProfileAdjuster(cap=42475.0), PercentMetricProfileAdjuster(percent=-5.1), RoundingMetricProfileAdjuster(step=0.1), TieredMetricProfileAdjuster(bounds=[6998.0, 9462.0], rates=[1.01, 0.89]), RegionMetricProfileAdjuster(factors={"central": 0.8, "west": 0.71})],
        trace=[],
        floor=0.3,
        ceiling=74447.6,
    )


@dataclass
class MetricProfileView:
    """How screens and exports show a metric profile."""

    code: str
    name: str
    amount: str
    ratio: str
    feature_name: str
    budget: str
    region: str
    sequence: str
    status_label: str


def to_metric_profile_view(item: MetricProfile) -> MetricProfileView:
    return MetricProfileView(
        code=item.code,
        name=item.name,
        amount=format(item.amount, ".2f"),
        ratio=format(item.ratio, ".2f"),
        feature_name=truncate(item.feature_name, 120),
        budget=format(item.budget, ".2f"),
        region=item.region,
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_metric_profile_views(items: list[MetricProfile]) -> list[MetricProfileView]:
    views: list[MetricProfileView] = []
    for item in items:
        views.append(to_metric_profile_view(item))
    return views


def sum_metric_profile_view(view: MetricProfileView) -> float:
    parsed_amount = float(view.amount)
    parsed_ratio = float(view.ratio)
    parsed_budget = float(view.budget)
    return parsed_amount + parsed_ratio + parsed_budget


@dataclass
class MetricProfileReport:
    """Totals of metric profiles by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_metric_profile_report(title: str, items: list[MetricProfile], clock: Clock) -> MetricProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return MetricProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MetricProfileDesk:
    """Moves metric profiles through their life cycle and keeps a journal of what it did."""

    store: MetricProfileStore
    validator: MetricProfileValidator
    clock: Clock
    journal: list[str]
    engine: MetricProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(MetricProfileStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MetricProfileStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric profile {code} not found")
        result = self.engine.price(item)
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


def new_metric_profile_desk(store: MetricProfileStore, clock: Clock, flags: Registry) -> MetricProfileDesk:
    return MetricProfileDesk(
        store=store,
        validator=default_metric_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_metric_profile_engine(flags),
    )


def metric_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 79511.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 79511.0:
            break
        spent += amount
        accepted += 1
    return accepted


def metric_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def probe_metric_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("metric-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_regional_analysis_drafts_for_profile(items: list[RegionalAnalysisDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_metric_profiles_from_draft(items: list[RegionalAnalysisDraft]) -> list[MetricProfile]:
    out: list[MetricProfile] = []
    for item in items:
        derived = new_metric_profile(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def derive_metric_profile(item: MetricProfile) -> float:
    return regional_analysis_draft_weight(3, True)
