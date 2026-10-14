"""Feature view mappings: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.ledger.evaluation_milestone import evaluation_milestone_weight
from acme_data.domains.mlops.evaluation.ledger.tiered_evaluation_estimate import TieredEvaluationEstimate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FeatureViewMappingStatus(StrEnum):
    """Where a feature view mapping is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FeatureViewMapping:
    """A feature view mapping. Its code is unique within a tenant."""

    code: str
    name: str
    retries: int
    limit: int
    unit: str
    sample_rate: float
    dataset_id: str
    partition: str
    owner_id: str
    status: FeatureViewMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewMappingStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FeatureViewMappingStatus) -> bool:
        match self.status:
            case FeatureViewMappingStatus.PROPOSED:
                return next_ == FeatureViewMappingStatus.APPROVED or next_ == FeatureViewMappingStatus.REJECTED
            case FeatureViewMappingStatus.APPROVED:
                match next_:
                    case FeatureViewMappingStatus.REJECTED | FeatureViewMappingStatus.WITHDRAWN:
                        return True
                return False
            case FeatureViewMappingStatus.REJECTED:
                match next_:
                    case FeatureViewMappingStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: FeatureViewMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_total(self) -> float:
        return round(float(self.retries) + self.sample_rate, 2)

    def copy(self) -> FeatureViewMapping:
        return FeatureViewMapping(
            code=self.code,
            name=self.name,
            retries=self.retries,
            limit=self.limit,
            unit=self.unit,
            sample_rate=self.sample_rate,
            dataset_id=self.dataset_id,
            partition=self.partition,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_feature_view_mapping(code: str, name: str) -> FeatureViewMapping:
    """Starts a feature view mapping in status proposed."""
    return FeatureViewMapping(
        code=code,
        name=name,
        retries=0,
        limit=0,
        unit="",
        sample_rate=0.0,
        dataset_id="",
        partition="",
        owner_id="",
        status=FeatureViewMappingStatus.PROPOSED,
    )


class FeatureViewMappingRule(Protocol):
    """A rule a feature view mapping must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewMapping) -> list[str]: ...


@dataclass
class FeatureViewMappingCodeLengthRule:
    max_length: int

    def check(self, item: FeatureViewMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewMappingCodePrefixRule:
    prefix: str

    def check(self, item: FeatureViewMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FeatureViewMappingRequiredUnitRule:
    message: str

    def check(self, item: FeatureViewMapping) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewMappingLimitRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewMapping) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FeatureViewMappingRequiredCodeRule:
    message: str

    def check(self, item: FeatureViewMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewMappingValidator:
    """Runs every rule of a feature view mapping."""

    rules: list[FeatureViewMappingRule]

    def validate(self, item: FeatureViewMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FeatureViewMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_mapping_validator() -> FeatureViewMappingValidator:
    return FeatureViewMappingValidator(
        rules=[FeatureViewMappingCodeLengthRule(max_length=32), FeatureViewMappingCodePrefixRule(prefix="Q"), FeatureViewMappingRequiredUnitRule(message="feature view mapping needs this field"), FeatureViewMappingLimitRangeRule(min=120, max=86400), FeatureViewMappingRequiredCodeRule(message="feature view mapping needs this field")],
    )


class FeatureViewMappingStore(Protocol):
    """Keeps feature view mappings by code."""

    def find(self, code: str) -> FeatureViewMapping | None: ...

    def save(self, item: FeatureViewMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewMapping]: ...


@dataclass
class MemoryFeatureViewMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewMapping]
    order: list[str]

    def find(self, code: str) -> FeatureViewMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewMapping) -> None:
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

    def list(self) -> list[FeatureViewMapping]:
        out: list[FeatureViewMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_mapping_store() -> FeatureViewMappingStore:
    return MemoryFeatureViewMappingStore(items={}, order=[])


@dataclass
class CachedFeatureViewMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewMappingStore
    entries: dict[str, FeatureViewMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewMapping]:
        return self.inner.list()


def new_cached_feature_view_mapping_store(
    inner: MemoryFeatureViewMappingStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewMappingStore:
    return CachedFeatureViewMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FeatureViewMappingQuery:
    """Selects feature view mappings. Empty fields match all."""

    unit: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewMapping) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewMapping]) -> list[FeatureViewMapping]:
        matched: list[FeatureViewMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_mappings(
    store: FeatureViewMappingStore,
    query: FeatureViewMappingQuery,
) -> list[FeatureViewMapping]:
    return query.apply(store.list())


class FeatureViewMappingAdjuster(Protocol):
    """One step of the feature view mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewMapping, value: float) -> float: ...


@dataclass
class PercentFeatureViewMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FeatureViewMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredFeatureViewMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FeatureViewMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FeatureViewMappingLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: FeatureViewMapping, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class RoundingFeatureViewMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FeatureViewMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedFeatureViewMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FeatureViewMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFeatureViewMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FeatureViewMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FeatureViewMappingEngine:
    """Runs the feature view mapping steps in order and keeps a trace of each."""

    steps: list[FeatureViewMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FeatureViewMapping) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[FeatureViewMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_feature_view_mapping_engine(flags: Registry) -> FeatureViewMappingEngine:
    return FeatureViewMappingEngine(
        steps=[PercentFeatureViewMappingAdjuster(percent=17.8), TieredFeatureViewMappingAdjuster(bounds=[3770.0, 5876.0], rates=[1.1, 0.98]), FeatureViewMappingLimitOffsetAdjuster(weight=0.19), RoundingFeatureViewMappingAdjuster(step=0.1), FlaggedFeatureViewMappingAdjuster(flags=flags, flag="feature-view-mapping-batched", percent=6.1), CapFeatureViewMappingAdjuster(cap=18329.0)],
        trace=[],
        floor=0.6,
        ceiling=73257.3,
    )


@dataclass
class FeatureViewMappingView:
    """How screens and exports show a feature view mapping."""

    code: str
    name: str
    retries: str
    limit_text: str
    unit: str
    sample_rate_text: str
    dataset_id: str
    partition: str
    owner_id: str
    status_label: str


def to_feature_view_mapping_view(item: FeatureViewMapping) -> FeatureViewMappingView:
    return FeatureViewMappingView(
        code=truncate(item.code, 120),
        name=item.name,
        retries=str(item.retries),
        limit_text=str(item.limit),
        unit=item.unit,
        sample_rate_text=format(item.sample_rate, ".2f"),
        dataset_id=truncate(item.dataset_id, 80),
        partition=item.partition,
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_mapping_views(items: list[FeatureViewMapping]) -> list[FeatureViewMappingView]:
    views: list[FeatureViewMappingView] = []
    for item in items:
        views.append(to_feature_view_mapping_view(item))
    return views


def sum_feature_view_mapping_view(view: FeatureViewMappingView) -> float:
    parsed_retries = int(view.retries)
    parsed_limit = int(view.limit_text)
    parsed_sample_rate = float(view.sample_rate_text)
    return float(parsed_retries) + float(parsed_limit) + parsed_sample_rate


@dataclass
class FeatureViewMappingReport:
    """Totals of feature view mappings by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_feature_view_mapping_report(
    title: str,
    items: list[FeatureViewMapping],
    clock: Clock,
) -> FeatureViewMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return FeatureViewMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def feature_view_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89529.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89529.0:
            break
        spent += amount
        accepted += 1
    return accepted


def feature_view_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def probe_feature_view_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("feature-view-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_tiered_evaluation_estimates_for_mapping(items: list[TieredEvaluationEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_feature_view_mappings_from_estimate(items: list[TieredEvaluationEstimate]) -> list[FeatureViewMapping]:
    out: list[FeatureViewMapping] = []
    for item in items:
        derived = new_feature_view_mapping(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_feature_view_mapping(item: FeatureViewMapping) -> float:
    return evaluation_milestone_weight(2, True)
