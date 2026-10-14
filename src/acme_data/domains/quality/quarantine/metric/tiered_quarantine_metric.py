"""Tiered quarantine metrics: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.run_policy.legacy_check_run_policy import (
    LegacyCheckRunPolicy,
    normalize_legacy_check_run_policy_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredQuarantineMetricStatus(StrEnum):
    """Where a tiered quarantine metric is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredQuarantineMetric:
    """A tiered quarantine metric. Its code is unique within a tenant."""

    code: str
    title: str
    country: str
    version: int
    null_ratio: float
    threshold: float
    status: TieredQuarantineMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredQuarantineMetricStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredQuarantineMetricStatus) -> bool:
        match self.status:
            case TieredQuarantineMetricStatus.PROPOSED:
                return next_ == TieredQuarantineMetricStatus.APPROVED or next_ == TieredQuarantineMetricStatus.WITHDRAWN
            case TieredQuarantineMetricStatus.APPROVED:
                return next_ == TieredQuarantineMetricStatus.REJECTED or next_ == TieredQuarantineMetricStatus.WITHDRAWN
            case TieredQuarantineMetricStatus.REJECTED:
                match next_:
                    case TieredQuarantineMetricStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: TieredQuarantineMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered quarantine metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_volume(self) -> float:
        return round(float(self.version) + self.threshold, 2)

    def copy(self) -> TieredQuarantineMetric:
        return TieredQuarantineMetric(
            code=self.code,
            title=self.title,
            country=self.country,
            version=self.version,
            null_ratio=self.null_ratio,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_tiered_quarantine_metric(code: str, title: str) -> TieredQuarantineMetric:
    """Starts a tiered quarantine metric in status proposed."""
    return TieredQuarantineMetric(
        code=code,
        title=title,
        country="",
        version=0,
        null_ratio=0.0,
        threshold=0.0,
        status=TieredQuarantineMetricStatus.PROPOSED,
    )


class TieredQuarantineMetricRule(Protocol):
    """A rule a tiered quarantine metric must pass. Check returns its problems, or none."""

    def check(self, item: TieredQuarantineMetric) -> list[str]: ...


@dataclass
class TieredQuarantineMetricNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: TieredQuarantineMetric) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredQuarantineMetricCodePrefixRule:
    prefix: str

    def check(self, item: TieredQuarantineMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredQuarantineMetricTitleLengthRule:
    max_length: int

    def check(self, item: TieredQuarantineMetric) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredQuarantineMetricAllowedCountryRule:
    allowed: list[str]

    def check(self, item: TieredQuarantineMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is not allowed"]
        return []


@dataclass
class TieredQuarantineMetricValidator:
    """Runs every rule of a tiered quarantine metric."""

    rules: list[TieredQuarantineMetricRule]

    def validate(self, item: TieredQuarantineMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredQuarantineMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredQuarantineMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_quarantine_metric_validator() -> TieredQuarantineMetricValidator:
    return TieredQuarantineMetricValidator(
        rules=[TieredQuarantineMetricNullRatioRangeRule(min=2.9, max=1709.2), TieredQuarantineMetricCodePrefixRule(prefix="Q"), TieredQuarantineMetricTitleLengthRule(max_length=80), TieredQuarantineMetricAllowedCountryRule(allowed=["weighted", "default"])],
    )


class TieredQuarantineMetricStore(Protocol):
    """Keeps tiered quarantine metrics by code."""

    def find(self, code: str) -> TieredQuarantineMetric | None: ...

    def save(self, item: TieredQuarantineMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredQuarantineMetric]: ...


@dataclass
class MemoryTieredQuarantineMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredQuarantineMetric]
    order: list[str]

    def find(self, code: str) -> TieredQuarantineMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredQuarantineMetric) -> None:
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

    def list(self) -> list[TieredQuarantineMetric]:
        out: list[TieredQuarantineMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_quarantine_metric_store() -> TieredQuarantineMetricStore:
    return MemoryTieredQuarantineMetricStore(items={}, order=[])


@dataclass
class CachedTieredQuarantineMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredQuarantineMetricStore
    entries: dict[str, TieredQuarantineMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredQuarantineMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredQuarantineMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredQuarantineMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredQuarantineMetric]:
        return self.inner.list()


def new_cached_tiered_quarantine_metric_store(
    inner: MemoryTieredQuarantineMetricStore,
    ttl: int,
    clock: Clock,
) -> TieredQuarantineMetricStore:
    return CachedTieredQuarantineMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredQuarantineMetricQuery:
    """Selects tiered quarantine metrics. Empty fields match all."""

    country: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredQuarantineMetric) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredQuarantineMetric]) -> list[TieredQuarantineMetric]:
        matched: list[TieredQuarantineMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_quarantine_metrics(
    store: TieredQuarantineMetricStore,
    query: TieredQuarantineMetricQuery,
) -> list[TieredQuarantineMetric]:
    return query.apply(store.list())


@dataclass
class TieredQuarantineMetricView:
    """How screens and exports show a tiered quarantine metric."""

    code: str
    title: str
    country_text: str
    version_text: str
    null_ratio_text: str
    threshold: str
    status_label: str


def to_tiered_quarantine_metric_view(item: TieredQuarantineMetric) -> TieredQuarantineMetricView:
    return TieredQuarantineMetricView(
        code=truncate(item.code, 80),
        title=item.title,
        country_text=item.country,
        version_text=str(item.version),
        null_ratio_text=format(item.null_ratio, ".2f"),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_quarantine_metric_views(items: list[TieredQuarantineMetric]) -> list[TieredQuarantineMetricView]:
    views: list[TieredQuarantineMetricView] = []
    for item in items:
        views.append(to_tiered_quarantine_metric_view(item))
    return views


def sum_tiered_quarantine_metric_view(view: TieredQuarantineMetricView) -> float:
    parsed_version = int(view.version_text)
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_threshold = float(view.threshold)
    return float(parsed_version) + parsed_null_ratio + parsed_threshold


def probe_tiered_quarantine_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-quarantine-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_quarantine_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def tiered_quarantine_metric_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_tiered_quarantine_metric_code(code: str) -> str:
    """Puts a tiered quarantine metric code in its canonical TQM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TQM-"):
        return clean
    return f"TQM-{clean.replace(' ', '-')}"


def summarize_legacy_check_run_policies_for_metric(items: list[LegacyCheckRunPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_tiered_quarantine_metrics_from_policy(items: list[LegacyCheckRunPolicy]) -> list[TieredQuarantineMetric]:
    out: list[TieredQuarantineMetric] = []
    for item in items:
        derived = new_tiered_quarantine_metric(item.code + "-copy", item.label())
        out.append(derived)
    return out


def split_tiered_quarantine_metric(item: TieredQuarantineMetric) -> str:
    return normalize_legacy_check_run_policy_code(item.code)
