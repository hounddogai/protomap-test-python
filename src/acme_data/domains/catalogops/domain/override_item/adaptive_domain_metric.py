"""Adaptive domain metrics: the record, its validation rules, stores, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.domain_baseline.global_domain_checkpoint import GlobalDomainCheckpoint
from acme_data.domains.catalogops.domain.domain_baseline.legacy_domain_baseline import legacy_domain_baseline_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AdaptiveDomainMetricStatus(StrEnum):
    """Where a adaptive domain metric is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveDomainMetric:
    """A adaptive domain metric. Its code is unique within a tenant."""

    code: str
    label: str
    column: str
    owner_team: str
    score: float
    pinned: bool
    freshness_hours: int
    null_ratio: float
    external_ref: str
    archived: bool
    schema_version: int
    status: AdaptiveDomainMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveDomainMetricStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveDomainMetricStatus) -> bool:
        match self.status:
            case AdaptiveDomainMetricStatus.PROPOSED:
                return next_ == AdaptiveDomainMetricStatus.REJECTED or next_ == AdaptiveDomainMetricStatus.WITHDRAWN
            case AdaptiveDomainMetricStatus.APPROVED:
                return next_ == AdaptiveDomainMetricStatus.REJECTED
            case AdaptiveDomainMetricStatus.REJECTED:
                return next_ == AdaptiveDomainMetricStatus.WITHDRAWN
        return False

    def move_to(self, next_: AdaptiveDomainMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive domain metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_value(self) -> float:
        return round(self.score - self.null_ratio, 2)

    def copy(self) -> AdaptiveDomainMetric:
        return AdaptiveDomainMetric(
            code=self.code,
            label=self.label,
            column=self.column,
            owner_team=self.owner_team,
            score=self.score,
            pinned=self.pinned,
            freshness_hours=self.freshness_hours,
            null_ratio=self.null_ratio,
            external_ref=self.external_ref,
            archived=self.archived,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_adaptive_domain_metric(code: str, label: str) -> AdaptiveDomainMetric:
    """Starts a adaptive domain metric in status proposed."""
    return AdaptiveDomainMetric(
        code=code,
        label=label,
        column="",
        owner_team="",
        score=0.0,
        pinned=False,
        freshness_hours=0,
        null_ratio=0.0,
        external_ref="",
        archived=False,
        schema_version=0,
        status=AdaptiveDomainMetricStatus.PROPOSED,
    )


class AdaptiveDomainMetricRule(Protocol):
    """A rule a adaptive domain metric must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveDomainMetric) -> list[str]: ...


@dataclass
class AdaptiveDomainMetricLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveDomainMetric) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveDomainMetricRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveDomainMetric) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDomainMetricOwnerTeamLengthRule:
    max_length: int

    def check(self, item: AdaptiveDomainMetric) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveDomainMetricCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveDomainMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveDomainMetricRequiredColumnRule:
    message: str

    def check(self, item: AdaptiveDomainMetric) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDomainMetricValidator:
    """Runs every rule of a adaptive domain metric."""

    rules: list[AdaptiveDomainMetricRule]

    def validate(self, item: AdaptiveDomainMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveDomainMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveDomainMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_domain_metric_validator() -> AdaptiveDomainMetricValidator:
    return AdaptiveDomainMetricValidator(
        rules=[AdaptiveDomainMetricLabelLengthRule(max_length=32), AdaptiveDomainMetricRequiredLabelRule(message="adaptive domain metric needs an entry"), AdaptiveDomainMetricOwnerTeamLengthRule(max_length=120), AdaptiveDomainMetricCodeLengthRule(max_length=1000), AdaptiveDomainMetricRequiredColumnRule(message="adaptive domain metric needs this field")],
    )


class AdaptiveDomainMetricStore(Protocol):
    """Keeps adaptive domain metrics by code."""

    def find(self, code: str) -> AdaptiveDomainMetric | None: ...

    def save(self, item: AdaptiveDomainMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveDomainMetric]: ...


@dataclass
class MemoryAdaptiveDomainMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveDomainMetric]
    order: list[str]

    def find(self, code: str) -> AdaptiveDomainMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveDomainMetric) -> None:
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

    def list(self) -> list[AdaptiveDomainMetric]:
        out: list[AdaptiveDomainMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_domain_metric_store() -> AdaptiveDomainMetricStore:
    return MemoryAdaptiveDomainMetricStore(items={}, order=[])


@dataclass
class CachedAdaptiveDomainMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveDomainMetricStore
    entries: dict[str, AdaptiveDomainMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveDomainMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveDomainMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveDomainMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveDomainMetric]:
        return self.inner.list()


def new_cached_adaptive_domain_metric_store(
    inner: MemoryAdaptiveDomainMetricStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveDomainMetricStore:
    return CachedAdaptiveDomainMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveDomainMetricQuery:
    """Selects adaptive domain metrics. Empty fields match all."""

    owner_team: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveDomainMetric) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveDomainMetric]) -> list[AdaptiveDomainMetric]:
        matched: list[AdaptiveDomainMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_domain_metrics(
    store: AdaptiveDomainMetricStore,
    query: AdaptiveDomainMetricQuery,
) -> list[AdaptiveDomainMetric]:
    return query.apply(store.list())


class AdaptiveDomainMetricStep(Protocol):
    """One step of the adaptive domain metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveDomainMetric, value: float) -> float: ...


@dataclass
class PercentAdaptiveDomainMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveDomainMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAdaptiveDomainMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveDomainMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedAdaptiveDomainMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveDomainMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAdaptiveDomainMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveDomainMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapAdaptiveDomainMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveDomainMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredAdaptiveDomainMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveDomainMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveDomainMetricEngine:
    """Runs the adaptive domain metric steps in order and keeps a trace of each."""

    steps: list[AdaptiveDomainMetricStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveDomainMetric) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveDomainMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_domain_metric_engine(flags: Registry) -> AdaptiveDomainMetricEngine:
    return AdaptiveDomainMetricEngine(
        steps=[PercentAdaptiveDomainMetricAdjuster(percent=-6.0), RoundingAdaptiveDomainMetricAdjuster(step=0.05), FlaggedAdaptiveDomainMetricAdjuster(flags=flags, flag="adaptive-domain-metric-seasonal", percent=-2.9), MinimumAdaptiveDomainMetricAdjuster(minimum=30.2), CapAdaptiveDomainMetricAdjuster(cap=8436.0), TieredAdaptiveDomainMetricAdjuster(bounds=[832.0, 2546.0], rates=[1.05, 1.05])],
        trace=[],
        floor=4.7,
        ceiling=33967.9,
    )


@dataclass
class AdaptiveDomainMetricView:
    """How screens and exports show a adaptive domain metric."""

    code_text: str
    label: str
    column: str
    owner_team: str
    score: str
    pinned_text: str
    freshness_hours: str
    null_ratio_text: str
    external_ref: str
    archived: str
    schema_version_text: str
    status_label: str


def to_adaptive_domain_metric_view(item: AdaptiveDomainMetric) -> AdaptiveDomainMetricView:
    return AdaptiveDomainMetricView(
        code_text=item.code,
        label=item.label,
        column=item.column,
        owner_team=item.owner_team,
        score=format(item.score, ".2f"),
        pinned_text=f"{item.pinned}",
        freshness_hours=str(item.freshness_hours),
        null_ratio_text=format(item.null_ratio, ".2f"),
        external_ref=truncate(item.external_ref, 64),
        archived=f"{item.archived}",
        schema_version_text=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_domain_metric_views(items: list[AdaptiveDomainMetric]) -> list[AdaptiveDomainMetricView]:
    views: list[AdaptiveDomainMetricView] = []
    for item in items:
        views.append(to_adaptive_domain_metric_view(item))
    return views


def sum_adaptive_domain_metric_view(view: AdaptiveDomainMetricView) -> float:
    parsed_score = float(view.score)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_null_ratio = float(view.null_ratio_text)
    return parsed_score + float(parsed_freshness_hours) + parsed_null_ratio


def probe_adaptive_domain_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-domain-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_domain_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def classify_adaptive_domain_metric(score: float) -> str:
    """Names the band a adaptive domain metric score falls in."""
    if score < 30.6:
        return "minimal"
    if score < 43.5:
        return "medium"
    if score < 45.5:
        return "watch"
    if score < 68.2:
        return "critical"
    return "elevated"


def normalize_adaptive_domain_metric_code(code: str) -> str:
    """Puts a adaptive domain metric code in its canonical ADM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ADM-"):
        return clean
    return f"ADM-{clean.replace(' ', '-')}"


def summarize_global_domain_checkpoints_for_metric(items: list[GlobalDomainCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_adaptive_domain_metrics_from_checkpoint(
    items: list[GlobalDomainCheckpoint],
) -> list[AdaptiveDomainMetric]:
    out: list[AdaptiveDomainMetric] = []
    for item in items:
        derived = new_adaptive_domain_metric(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def apply_adaptive_domain_metric(item: AdaptiveDomainMetric) -> str:
    return legacy_domain_baseline_bucket(item.effective_value())
