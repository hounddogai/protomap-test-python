"""Lenient feature view snapshots: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.quota.feature_view_allocation import feature_view_allocation_bucket
from acme_data.domains.mlops.feature_view.quota.feature_view_quota import FeatureViewQuota
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientFeatureViewSnapshotStatus(StrEnum):
    """Where a lenient feature view snapshot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientFeatureViewSnapshot:
    """One lenient feature view snapshot, with what the planners need to act on it."""

    code: str
    title: str
    score: float
    drift: float
    weight: float
    external_ref: str
    batch_size: int
    limit: int
    country: str
    region: str
    status: LenientFeatureViewSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientFeatureViewSnapshotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientFeatureViewSnapshotStatus) -> bool:
        match self.status:
            case LenientFeatureViewSnapshotStatus.OPEN:
                return next_ == LenientFeatureViewSnapshotStatus.IN_REVIEW or next_ == LenientFeatureViewSnapshotStatus.REOPENED
            case LenientFeatureViewSnapshotStatus.IN_REVIEW:
                return next_ == LenientFeatureViewSnapshotStatus.REOPENED or next_ == LenientFeatureViewSnapshotStatus.ARCHIVED
            case LenientFeatureViewSnapshotStatus.RESOLVED:
                match next_:
                    case LenientFeatureViewSnapshotStatus.REOPENED | LenientFeatureViewSnapshotStatus.ARCHIVED:
                        return True
                return False
            case LenientFeatureViewSnapshotStatus.REOPENED:
                match next_:
                    case LenientFeatureViewSnapshotStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientFeatureViewSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient feature view snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient feature view snapshot'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.weight + self.score, 2)

    def copy(self) -> LenientFeatureViewSnapshot:
        return LenientFeatureViewSnapshot(
            code=self.code,
            title=self.title,
            score=self.score,
            drift=self.drift,
            weight=self.weight,
            external_ref=self.external_ref,
            batch_size=self.batch_size,
            limit=self.limit,
            country=self.country,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_lenient_feature_view_snapshot(code: str, title: str) -> LenientFeatureViewSnapshot:
    """Starts a lenient feature view snapshot in status open."""
    return LenientFeatureViewSnapshot(
        code=code,
        title=title,
        score=0.0,
        drift=0.0,
        weight=0.0,
        external_ref="",
        batch_size=0,
        limit=0,
        country="",
        region="",
        status=LenientFeatureViewSnapshotStatus.OPEN,
    )


class LenientFeatureViewSnapshotRule(Protocol):
    """A rule a lenient feature view snapshot must pass. Check returns its problems, or none."""

    def check(self, item: LenientFeatureViewSnapshot) -> list[str]: ...


@dataclass
class LenientFeatureViewSnapshotRequiredExternalRefRule:
    message: str

    def check(self, item: LenientFeatureViewSnapshot) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientFeatureViewSnapshotRequiredCountryRule:
    message: str

    def check(self, item: LenientFeatureViewSnapshot) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientFeatureViewSnapshotRequiredCodeRule:
    message: str

    def check(self, item: LenientFeatureViewSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientFeatureViewSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: LenientFeatureViewSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientFeatureViewSnapshotValidator:
    """Runs every rule of a lenient feature view snapshot."""

    rules: list[LenientFeatureViewSnapshotRule]

    def validate(self, item: LenientFeatureViewSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientFeatureViewSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientFeatureViewSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_feature_view_snapshot_validator() -> LenientFeatureViewSnapshotValidator:
    return LenientFeatureViewSnapshotValidator(
        rules=[LenientFeatureViewSnapshotRequiredExternalRefRule(message="lenient feature view snapshot needs an entry"), LenientFeatureViewSnapshotRequiredCountryRule(message="lenient feature view snapshot needs an entry"), LenientFeatureViewSnapshotRequiredCodeRule(message="lenient feature view snapshot needs a value"), LenientFeatureViewSnapshotCodeLengthRule(max_length=255)],
    )


class LenientFeatureViewSnapshotStore(Protocol):
    """Keeps lenient feature view snapshots by code."""

    def find(self, code: str) -> LenientFeatureViewSnapshot | None: ...

    def save(self, item: LenientFeatureViewSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientFeatureViewSnapshot]: ...


@dataclass
class MemoryLenientFeatureViewSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientFeatureViewSnapshot]
    order: list[str]

    def find(self, code: str) -> LenientFeatureViewSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientFeatureViewSnapshot) -> None:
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

    def list(self) -> list[LenientFeatureViewSnapshot]:
        out: list[LenientFeatureViewSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_feature_view_snapshot_store() -> LenientFeatureViewSnapshotStore:
    return MemoryLenientFeatureViewSnapshotStore(items={}, order=[])


@dataclass
class CachedLenientFeatureViewSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientFeatureViewSnapshotStore
    entries: dict[str, LenientFeatureViewSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientFeatureViewSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientFeatureViewSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientFeatureViewSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientFeatureViewSnapshot]:
        return self.inner.list()


def new_cached_lenient_feature_view_snapshot_store(
    inner: MemoryLenientFeatureViewSnapshotStore,
    ttl: int,
    clock: Clock,
) -> LenientFeatureViewSnapshotStore:
    return CachedLenientFeatureViewSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientFeatureViewSnapshotQuery:
    """Selects lenient feature view snapshots. Empty fields match all."""

    country: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientFeatureViewSnapshot) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientFeatureViewSnapshot]) -> list[LenientFeatureViewSnapshot]:
        matched: list[LenientFeatureViewSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_feature_view_snapshots(
    store: LenientFeatureViewSnapshotStore,
    query: LenientFeatureViewSnapshotQuery,
) -> list[LenientFeatureViewSnapshot]:
    return query.apply(store.list())


class LenientFeatureViewSnapshotFactor(Protocol):
    """One step of the lenient feature view snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientFeatureViewSnapshot, value: float) -> float: ...


@dataclass
class FlaggedLenientFeatureViewSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientFeatureViewSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLenientFeatureViewSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientFeatureViewSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentLenientFeatureViewSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientFeatureViewSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLenientFeatureViewSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientFeatureViewSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLenientFeatureViewSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientFeatureViewSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientFeatureViewSnapshotEngine:
    """Runs the lenient feature view snapshot steps in order and keeps a trace of each."""

    steps: list[LenientFeatureViewSnapshotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientFeatureViewSnapshot) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[LenientFeatureViewSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_feature_view_snapshot_engine(flags: Registry) -> LenientFeatureViewSnapshotEngine:
    return LenientFeatureViewSnapshotEngine(
        steps=[FlaggedLenientFeatureViewSnapshotAdjuster(flags=flags, flag="lenient-feature-view-snapshot-fallback", percent=7.8), TieredLenientFeatureViewSnapshotAdjuster(bounds=[1170.0, 1533.0, 4775.0], rates=[1.05, 0.9, 0.89]), PercentLenientFeatureViewSnapshotAdjuster(percent=-11.0), RoundingLenientFeatureViewSnapshotAdjuster(step=0.05), MinimumLenientFeatureViewSnapshotAdjuster(minimum=4.4)],
        trace=[],
        floor=0.4,
        ceiling=33969.1,
    )


@dataclass
class LenientFeatureViewSnapshotView:
    """How screens and exports show a lenient feature view snapshot."""

    code: str
    title: str
    score: str
    drift: str
    weight: str
    external_ref: str
    batch_size: str
    limit_text: str
    country_text: str
    region_text: str
    status_label: str


def to_lenient_feature_view_snapshot_view(item: LenientFeatureViewSnapshot) -> LenientFeatureViewSnapshotView:
    return LenientFeatureViewSnapshotView(
        code=item.code,
        title=item.title,
        score=format(item.score, ".2f"),
        drift=format(item.drift, ".2f"),
        weight=format(item.weight, ".2f"),
        external_ref=item.external_ref,
        batch_size=str(item.batch_size),
        limit_text=str(item.limit),
        country_text=truncate(item.country, 80),
        region_text=truncate(item.region, 64),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_feature_view_snapshot_views(
    items: list[LenientFeatureViewSnapshot],
) -> list[LenientFeatureViewSnapshotView]:
    views: list[LenientFeatureViewSnapshotView] = []
    for item in items:
        views.append(to_lenient_feature_view_snapshot_view(item))
    return views


def sum_lenient_feature_view_snapshot_view(view: LenientFeatureViewSnapshotView) -> float:
    parsed_score = float(view.score)
    parsed_drift = float(view.drift)
    parsed_weight = float(view.weight)
    return parsed_score + parsed_drift + parsed_weight


@dataclass
class LenientFeatureViewSnapshotReport:
    """Totals of lenient feature view snapshots by country."""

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


def build_lenient_feature_view_snapshot_report(
    title: str,
    items: list[LenientFeatureViewSnapshot],
    clock: Clock,
) -> LenientFeatureViewSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return LenientFeatureViewSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_feature_view_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7296.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7296.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_lenient_feature_view_snapshot(score: float) -> str:
    """Names the band a lenient feature view snapshot score falls in."""
    if score < 15.2:
        return "medium"
    if score < 16.8:
        return "low"
    if score < 85.1:
        return "critical"
    return "watch"


def normalize_lenient_feature_view_snapshot_code(code: str) -> str:
    """Puts a lenient feature view snapshot code in its canonical LFVS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LFVS-"):
        return clean
    return f"LFVS-{clean.replace(' ', '-')}"


def lenient_feature_view_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_feature_view_quotas_for_snapshot(items: list[FeatureViewQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_lenient_feature_view_snapshots_from_quota(
    items: list[FeatureViewQuota],
) -> list[LenientFeatureViewSnapshot]:
    out: list[LenientFeatureViewSnapshot] = []
    for item in items:
        derived = new_lenient_feature_view_snapshot(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def compute_lenient_feature_view_snapshot(item: LenientFeatureViewSnapshot) -> str:
    return feature_view_allocation_bucket(item.weighted_value())
