"""Glossary term snapshots: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.metric.manual_domain_rule import manual_domain_rule_bucket
from acme_data.domains.catalogops.domain.metric.rolling_domain_rollup import RollingDomainRollup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlossaryTermSnapshotStatus(StrEnum):
    """Where a glossary term snapshot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlossaryTermSnapshot:
    """One glossary term snapshot, with what the planners need to act on it."""

    code: str
    title: str
    archived: bool
    maximum: float
    ratio: float
    cost: float
    feature_name: str
    label: str
    grace_days: int
    region: str
    status: GlossaryTermSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermSnapshotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermSnapshotStatus) -> bool:
        match self.status:
            case GlossaryTermSnapshotStatus.PLANNED:
                return next_ == GlossaryTermSnapshotStatus.COMPLETED
            case GlossaryTermSnapshotStatus.SCHEDULED:
                return next_ == GlossaryTermSnapshotStatus.IN_PROGRESS or next_ == GlossaryTermSnapshotStatus.COMPLETED
            case GlossaryTermSnapshotStatus.IN_PROGRESS:
                return next_ == GlossaryTermSnapshotStatus.COMPLETED or next_ == GlossaryTermSnapshotStatus.CANCELLED
            case GlossaryTermSnapshotStatus.COMPLETED:
                return next_ == GlossaryTermSnapshotStatus.CANCELLED
        return False

    def move_to(self, next_: GlossaryTermSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_volume(self) -> float:
        return round(self.maximum - float(self.grace_days), 2)

    def copy(self) -> GlossaryTermSnapshot:
        return GlossaryTermSnapshot(
            code=self.code,
            title=self.title,
            archived=self.archived,
            maximum=self.maximum,
            ratio=self.ratio,
            cost=self.cost,
            feature_name=self.feature_name,
            label=self.label,
            grace_days=self.grace_days,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_glossary_term_snapshot(code: str, title: str) -> GlossaryTermSnapshot:
    """Starts a glossary term snapshot in status planned."""
    return GlossaryTermSnapshot(
        code=code,
        title=title,
        archived=False,
        maximum=0.0,
        ratio=0.0,
        cost=0.0,
        feature_name="",
        label="",
        grace_days=0,
        region="",
        status=GlossaryTermSnapshotStatus.PLANNED,
    )


class GlossaryTermSnapshotRule(Protocol):
    """A rule a glossary term snapshot must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermSnapshot) -> list[str]: ...


@dataclass
class GlossaryTermSnapshotCostRangeRule:
    min: float
    max: float

    def check(self, item: GlossaryTermSnapshot) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlossaryTermSnapshotFeatureNameLengthRule:
    max_length: int

    def check(self, item: GlossaryTermSnapshot) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermSnapshotAllowedRegionRule:
    allowed: list[str]

    def check(self, item: GlossaryTermSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is out of range"]
        return []


@dataclass
class GlossaryTermSnapshotTitleLengthRule:
    max_length: int

    def check(self, item: GlossaryTermSnapshot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermSnapshotValidator:
    """Runs every rule of a glossary term snapshot."""

    rules: list[GlossaryTermSnapshotRule]

    def validate(self, item: GlossaryTermSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlossaryTermSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_snapshot_validator() -> GlossaryTermSnapshotValidator:
    return GlossaryTermSnapshotValidator(
        rules=[GlossaryTermSnapshotCostRangeRule(min=4.2, max=2434.7), GlossaryTermSnapshotFeatureNameLengthRule(max_length=3600), GlossaryTermSnapshotAllowedRegionRule(allowed=[]), GlossaryTermSnapshotTitleLengthRule(max_length=120)],
    )


class GlossaryTermSnapshotStore(Protocol):
    """Keeps glossary term snapshots by code."""

    def find(self, code: str) -> GlossaryTermSnapshot | None: ...

    def save(self, item: GlossaryTermSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermSnapshot]: ...


@dataclass
class MemoryGlossaryTermSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermSnapshot]
    order: list[str]

    def find(self, code: str) -> GlossaryTermSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermSnapshot) -> None:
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

    def list(self) -> list[GlossaryTermSnapshot]:
        out: list[GlossaryTermSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_snapshot_store() -> GlossaryTermSnapshotStore:
    return MemoryGlossaryTermSnapshotStore(items={}, order=[])


@dataclass
class CachedGlossaryTermSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermSnapshotStore
    entries: dict[str, GlossaryTermSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermSnapshot]:
        return self.inner.list()


def new_cached_glossary_term_snapshot_store(
    inner: MemoryGlossaryTermSnapshotStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermSnapshotStore:
    return CachedGlossaryTermSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermSnapshotQuery:
    """Selects glossary term snapshots. Empty fields match all."""

    region: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermSnapshot) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermSnapshot]) -> list[GlossaryTermSnapshot]:
        matched: list[GlossaryTermSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_snapshots(
    store: GlossaryTermSnapshotStore,
    query: GlossaryTermSnapshotQuery,
) -> list[GlossaryTermSnapshot]:
    return query.apply(store.list())


class GlossaryTermSnapshotFactor(Protocol):
    """One step of the glossary term snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermSnapshot, value: float) -> float: ...


@dataclass
class RegionGlossaryTermSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: GlossaryTermSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingGlossaryTermSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlossaryTermSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentGlossaryTermSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlossaryTermSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlossaryTermSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlossaryTermSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlossaryTermSnapshotEngine:
    """Runs the glossary term snapshot steps in order and keeps a trace of each."""

    steps: list[GlossaryTermSnapshotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlossaryTermSnapshot) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[GlossaryTermSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_glossary_term_snapshot_engine() -> GlossaryTermSnapshotEngine:
    return GlossaryTermSnapshotEngine(
        steps=[RegionGlossaryTermSnapshotAdjuster(factors={"east": 0.98, "central": 1.02}), RoundingGlossaryTermSnapshotAdjuster(step=1.0), PercentGlossaryTermSnapshotAdjuster(percent=-0.6), MinimumGlossaryTermSnapshotAdjuster(minimum=38.3)],
        trace=[],
        floor=2.6,
        ceiling=36066.5,
    )


@dataclass
class GlossaryTermSnapshotView:
    """How screens and exports show a glossary term snapshot."""

    code_text: str
    title: str
    archived: str
    maximum: str
    ratio: str
    cost: str
    feature_name: str
    label: str
    grace_days: str
    region: str
    status_label: str


def to_glossary_term_snapshot_view(item: GlossaryTermSnapshot) -> GlossaryTermSnapshotView:
    return GlossaryTermSnapshotView(
        code_text=item.code,
        title=item.title,
        archived=f"{item.archived}",
        maximum=format(item.maximum, ".2f"),
        ratio=format(item.ratio, ".2f"),
        cost=format(item.cost, ".2f"),
        feature_name=truncate(item.feature_name, 120),
        label=item.label,
        grace_days=str(item.grace_days),
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_snapshot_views(items: list[GlossaryTermSnapshot]) -> list[GlossaryTermSnapshotView]:
    views: list[GlossaryTermSnapshotView] = []
    for item in items:
        views.append(to_glossary_term_snapshot_view(item))
    return views


def sum_glossary_term_snapshot_view(view: GlossaryTermSnapshotView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_ratio = float(view.ratio)
    parsed_cost = float(view.cost)
    return parsed_maximum + parsed_ratio + parsed_cost


@dataclass
class GlossaryTermSnapshotReport:
    """Totals of glossary term snapshots by region."""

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


def build_glossary_term_snapshot_report(
    title: str,
    items: list[GlossaryTermSnapshot],
    clock: Clock,
) -> GlossaryTermSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return GlossaryTermSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def glossary_term_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.79
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_glossary_term_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_rolling_domain_rollups_for_snapshot(items: list[RollingDomainRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_glossary_term_snapshots_from_rollup(items: list[RollingDomainRollup]) -> list[GlossaryTermSnapshot]:
    out: list[GlossaryTermSnapshot] = []
    for item in items:
        derived = new_glossary_term_snapshot(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def merge_glossary_term_snapshot(item: GlossaryTermSnapshot) -> str:
    return manual_domain_rule_bucket(item.adjusted_volume())
