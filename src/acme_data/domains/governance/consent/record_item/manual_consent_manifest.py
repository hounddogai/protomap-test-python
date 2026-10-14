"""Manual consent manifests: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualConsentManifestStatus(StrEnum):
    """Where a manual consent manifest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualConsentManifest:
    """One manual consent manifest, with what the planners need to act on it."""

    code: str
    label: str
    capacity: int
    expires_at: int
    minimum: float
    drift: float
    partition: str
    status: ManualConsentManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualConsentManifestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualConsentManifestStatus) -> bool:
        match self.status:
            case ManualConsentManifestStatus.IDLE:
                match next_:
                    case ManualConsentManifestStatus.WARMING | ManualConsentManifestStatus.DRAINING:
                        return True
                return False
            case ManualConsentManifestStatus.WARMING:
                match next_:
                    case ManualConsentManifestStatus.READY | ManualConsentManifestStatus.STOPPED:
                        return True
                return False
            case ManualConsentManifestStatus.READY:
                return next_ == ManualConsentManifestStatus.DRAINING or next_ == ManualConsentManifestStatus.STOPPED
            case ManualConsentManifestStatus.DRAINING:
                return next_ == ManualConsentManifestStatus.STOPPED
        return False

    def move_to(self, next_: ManualConsentManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual consent manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_volume(self) -> float:
        return round(self.drift + self.minimum, 2)

    def copy(self) -> ManualConsentManifest:
        return ManualConsentManifest(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            expires_at=self.expires_at,
            minimum=self.minimum,
            drift=self.drift,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_consent_manifest(code: str, label: str) -> ManualConsentManifest:
    """Starts a manual consent manifest in status idle."""
    return ManualConsentManifest(
        code=code,
        label=label,
        capacity=0,
        expires_at=0,
        minimum=0.0,
        drift=0.0,
        partition="",
        status=ManualConsentManifestStatus.IDLE,
    )


class ManualConsentManifestRule(Protocol):
    """A rule a manual consent manifest must pass. Check returns its problems, or none."""

    def check(self, item: ManualConsentManifest) -> list[str]: ...


@dataclass
class ManualConsentManifestCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ManualConsentManifest) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualConsentManifestMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ManualConsentManifest) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class ManualConsentManifestLabelLengthRule:
    max_length: int

    def check(self, item: ManualConsentManifest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualConsentManifestExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualConsentManifest) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class ManualConsentManifestCodeLengthRule:
    max_length: int

    def check(self, item: ManualConsentManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualConsentManifestValidator:
    """Runs every rule of a manual consent manifest."""

    rules: list[ManualConsentManifestRule]

    def validate(self, item: ManualConsentManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualConsentManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualConsentManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_consent_manifest_validator() -> ManualConsentManifestValidator:
    return ManualConsentManifestValidator(
        rules=[ManualConsentManifestCapacityRangeRule(min=1000, max=86400), ManualConsentManifestMinimumRangeRule(min=6.4, max=1846.3), ManualConsentManifestLabelLengthRule(max_length=64), ManualConsentManifestExpiresAtRangeRule(min=120, max=255), ManualConsentManifestCodeLengthRule(max_length=120)],
    )


class ManualConsentManifestStore(Protocol):
    """Keeps manual consent manifests by code."""

    def find(self, code: str) -> ManualConsentManifest | None: ...

    def save(self, item: ManualConsentManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualConsentManifest]: ...


@dataclass
class MemoryManualConsentManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualConsentManifest]
    order: list[str]

    def find(self, code: str) -> ManualConsentManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualConsentManifest) -> None:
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

    def list(self) -> list[ManualConsentManifest]:
        out: list[ManualConsentManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_consent_manifest_store() -> ManualConsentManifestStore:
    return MemoryManualConsentManifestStore(items={}, order=[])


@dataclass
class CachedManualConsentManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualConsentManifestStore
    entries: dict[str, ManualConsentManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualConsentManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualConsentManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualConsentManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualConsentManifest]:
        return self.inner.list()


def new_cached_manual_consent_manifest_store(
    inner: MemoryManualConsentManifestStore,
    ttl: int,
    clock: Clock,
) -> ManualConsentManifestStore:
    return CachedManualConsentManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualConsentManifestQuery:
    """Selects manual consent manifests. Empty fields match all."""

    label: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualConsentManifest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualConsentManifest]) -> list[ManualConsentManifest]:
        matched: list[ManualConsentManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_consent_manifests(
    store: ManualConsentManifestStore,
    query: ManualConsentManifestQuery,
) -> list[ManualConsentManifest]:
    return query.apply(store.list())


class ManualConsentManifestFactor(Protocol):
    """One step of the manual consent manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualConsentManifest, value: float) -> float: ...


@dataclass
class PercentManualConsentManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualConsentManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingManualConsentManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualConsentManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelManualConsentManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ManualConsentManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualConsentManifestEngine:
    """Runs the manual consent manifest steps in order and keeps a trace of each."""

    steps: list[ManualConsentManifestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualConsentManifest) -> float:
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

    def evaluate_all(self, items: list[ManualConsentManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_consent_manifest_engine() -> ManualConsentManifestEngine:
    return ManualConsentManifestEngine(
        steps=[PercentManualConsentManifestAdjuster(percent=24.9), RoundingManualConsentManifestAdjuster(step=0.1), LabelManualConsentManifestAdjuster(factors={"retail": 1.19, "online": 0.74, "west": 1.01})],
        trace=[],
        floor=1.5,
        ceiling=89775.3,
    )


@dataclass
class ManualConsentManifestReport:
    """Totals of manual consent manifests by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_manual_consent_manifest_report(
    title: str,
    items: list[ManualConsentManifest],
    clock: Clock,
) -> ManualConsentManifestReport:
    groups: dict[str, list[ManualConsentManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualConsentManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return ManualConsentManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_consent_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def classify_manual_consent_manifest(score: float) -> str:
    """Names the band a manual consent manifest score falls in."""
    if score < 9.6:
        return "medium"
    if score < 50.2:
        return "elevated"
    if score < 99.2:
        return "ok"
    return "low"


def manual_consent_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
