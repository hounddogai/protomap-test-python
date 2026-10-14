"""Pending view manifests: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingViewManifestStatus(StrEnum):
    """Where a pending view manifest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingViewManifest:
    """The record of a pending view manifest and its current status."""

    code: str
    title: str
    margin: float
    threshold: float
    score: float
    starts_at: int
    status: PendingViewManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingViewManifestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingViewManifestStatus) -> bool:
        match self.status:
            case PendingViewManifestStatus.CREATED:
                return next_ == PendingViewManifestStatus.PUBLISHED or next_ == PendingViewManifestStatus.RETIRED
            case PendingViewManifestStatus.VALIDATED:
                return next_ == PendingViewManifestStatus.PUBLISHED or next_ == PendingViewManifestStatus.RETIRED
            case PendingViewManifestStatus.PUBLISHED:
                return next_ == PendingViewManifestStatus.RETIRED
        return False

    def move_to(self, next_: PendingViewManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending view manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_volume(self) -> float:
        return round(self.threshold - float(self.starts_at), 2)

    def copy(self) -> PendingViewManifest:
        return PendingViewManifest(
            code=self.code,
            title=self.title,
            margin=self.margin,
            threshold=self.threshold,
            score=self.score,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_view_manifest(code: str, title: str) -> PendingViewManifest:
    """Starts a pending view manifest in status created."""
    return PendingViewManifest(
        code=code,
        title=title,
        margin=0.0,
        threshold=0.0,
        score=0.0,
        starts_at=0,
        status=PendingViewManifestStatus.CREATED,
    )


class PendingViewManifestRule(Protocol):
    """A rule a pending view manifest must pass. Check returns its problems, or none."""

    def check(self, item: PendingViewManifest) -> list[str]: ...


@dataclass
class PendingViewManifestMarginRangeRule:
    min: float
    max: float

    def check(self, item: PendingViewManifest) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class PendingViewManifestTitleLengthRule:
    max_length: int

    def check(self, item: PendingViewManifest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingViewManifestThresholdRangeRule:
    min: float
    max: float

    def check(self, item: PendingViewManifest) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingViewManifestValidator:
    """Runs every rule of a pending view manifest."""

    rules: list[PendingViewManifestRule]

    def validate(self, item: PendingViewManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingViewManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingViewManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_view_manifest_validator() -> PendingViewManifestValidator:
    return PendingViewManifestValidator(
        rules=[PendingViewManifestMarginRangeRule(min=9.1, max=4609.8), PendingViewManifestTitleLengthRule(max_length=120), PendingViewManifestThresholdRangeRule(min=1.3, max=3281.3)],
    )


class PendingViewManifestStore(Protocol):
    """Keeps pending view manifests by code."""

    def find(self, code: str) -> PendingViewManifest | None: ...

    def save(self, item: PendingViewManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingViewManifest]: ...


@dataclass
class MemoryPendingViewManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingViewManifest]
    order: list[str]

    def find(self, code: str) -> PendingViewManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingViewManifest) -> None:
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

    def list(self) -> list[PendingViewManifest]:
        out: list[PendingViewManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_view_manifest_store() -> PendingViewManifestStore:
    return MemoryPendingViewManifestStore(items={}, order=[])


@dataclass
class CachedPendingViewManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingViewManifestStore
    entries: dict[str, PendingViewManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingViewManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingViewManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingViewManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingViewManifest]:
        return self.inner.list()


def new_cached_pending_view_manifest_store(
    inner: MemoryPendingViewManifestStore,
    ttl: int,
    clock: Clock,
) -> PendingViewManifestStore:
    return CachedPendingViewManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingViewManifestQuery:
    """Selects pending view manifests. Empty fields match all."""

    title: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingViewManifest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingViewManifest]) -> list[PendingViewManifest]:
        matched: list[PendingViewManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_view_manifests(
    store: PendingViewManifestStore,
    query: PendingViewManifestQuery,
) -> list[PendingViewManifest]:
    return query.apply(store.list())


class PendingViewManifestModifier(Protocol):
    """One step of the pending view manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingViewManifest, value: float) -> float: ...


@dataclass
class MinimumPendingViewManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingViewManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapPendingViewManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingViewManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredPendingViewManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingViewManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPendingViewManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingViewManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitlePendingViewManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PendingViewManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentPendingViewManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingViewManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingViewManifestEngine:
    """Runs the pending view manifest steps in order and keeps a trace of each."""

    steps: list[PendingViewManifestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingViewManifest) -> float:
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

    def evaluate_all(self, items: list[PendingViewManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_view_manifest_engine() -> PendingViewManifestEngine:
    return PendingViewManifestEngine(
        steps=[MinimumPendingViewManifestAdjuster(minimum=26.2), CapPendingViewManifestAdjuster(cap=24430.0), TieredPendingViewManifestAdjuster(bounds=[1230.0, 4805.0, 5718.0, 8022.0], rates=[0.87, 1.19, 1.13, 1.19]), RoundingPendingViewManifestAdjuster(step=0.05), TitlePendingViewManifestAdjuster(factors={"online": 1.09, "south": 0.94, "west": 1.35}), PercentPendingViewManifestAdjuster(percent=2.2)],
        trace=[],
        floor=4.3,
        ceiling=24160.3,
    )


@dataclass
class PendingViewManifestReport:
    """Totals of pending view manifests by title."""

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


def build_pending_view_manifest_report(
    title: str,
    items: list[PendingViewManifest],
    clock: Clock,
) -> PendingViewManifestReport:
    groups: dict[str, list[PendingViewManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingViewManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return PendingViewManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_pending_view_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-view-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_view_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def normalize_pending_view_manifest_code(code: str) -> str:
    """Puts a pending view manifest code in its canonical PVM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PVM-"):
        return clean
    return f"PVM-{clean.replace(' ', '-')}"
