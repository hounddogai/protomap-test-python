"""Lenient deployment baselines: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class LenientDeploymentBaselineStatus(StrEnum):
    """Where a lenient deployment baseline is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientDeploymentBaseline:
    """A lenient deployment baseline as the deployment team keeps it."""

    code: str
    title: str
    checksum: str
    weight: float
    rate: float
    duration_minutes: int
    segment: str
    notes: str
    drift: float
    status: LenientDeploymentBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientDeploymentBaselineStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientDeploymentBaselineStatus) -> bool:
        match self.status:
            case LenientDeploymentBaselineStatus.OPEN:
                return next_ == LenientDeploymentBaselineStatus.REOPENED or next_ == LenientDeploymentBaselineStatus.ARCHIVED
            case LenientDeploymentBaselineStatus.IN_REVIEW:
                match next_:
                    case LenientDeploymentBaselineStatus.ARCHIVED:
                        return True
                return False
            case LenientDeploymentBaselineStatus.RESOLVED:
                match next_:
                    case LenientDeploymentBaselineStatus.REOPENED | LenientDeploymentBaselineStatus.ARCHIVED:
                        return True
                return False
            case LenientDeploymentBaselineStatus.REOPENED:
                match next_:
                    case LenientDeploymentBaselineStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientDeploymentBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient deployment baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient deployment baseline'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.rate - self.weight, 2)

    def copy(self) -> LenientDeploymentBaseline:
        return LenientDeploymentBaseline(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            weight=self.weight,
            rate=self.rate,
            duration_minutes=self.duration_minutes,
            segment=self.segment,
            notes=self.notes,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_lenient_deployment_baseline(code: str, title: str) -> LenientDeploymentBaseline:
    """Starts a lenient deployment baseline in status open."""
    return LenientDeploymentBaseline(
        code=code,
        title=title,
        checksum="",
        weight=0.0,
        rate=0.0,
        duration_minutes=0,
        segment="",
        notes="",
        drift=0.0,
        status=LenientDeploymentBaselineStatus.OPEN,
    )


class LenientDeploymentBaselineRule(Protocol):
    """A rule a lenient deployment baseline must pass. Check returns its problems, or none."""

    def check(self, item: LenientDeploymentBaseline) -> list[str]: ...


@dataclass
class LenientDeploymentBaselineAllowedTitleRule:
    allowed: list[str]

    def check(self, item: LenientDeploymentBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is not allowed"]
        return []


@dataclass
class LenientDeploymentBaselineDriftRangeRule:
    min: float
    max: float

    def check(self, item: LenientDeploymentBaseline) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientDeploymentBaselineWeightRangeRule:
    min: float
    max: float

    def check(self, item: LenientDeploymentBaseline) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class LenientDeploymentBaselineRateRangeRule:
    min: float
    max: float

    def check(self, item: LenientDeploymentBaseline) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientDeploymentBaselineRequiredTitleRule:
    message: str

    def check(self, item: LenientDeploymentBaseline) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientDeploymentBaselineValidator:
    """Runs every rule of a lenient deployment baseline."""

    rules: list[LenientDeploymentBaselineRule]

    def validate(self, item: LenientDeploymentBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientDeploymentBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientDeploymentBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_deployment_baseline_validator() -> LenientDeploymentBaselineValidator:
    return LenientDeploymentBaselineValidator(
        rules=[LenientDeploymentBaselineAllowedTitleRule(allowed=["batched", "pending", "global"]), LenientDeploymentBaselineDriftRangeRule(min=9.7, max=3888.9), LenientDeploymentBaselineWeightRangeRule(min=3.4, max=4984.8), LenientDeploymentBaselineRateRangeRule(min=1.6, max=3889.4), LenientDeploymentBaselineRequiredTitleRule(message="lenient deployment baseline needs an entry")],
    )


class LenientDeploymentBaselineStore(Protocol):
    """Keeps lenient deployment baselines by code."""

    def find(self, code: str) -> LenientDeploymentBaseline | None: ...

    def save(self, item: LenientDeploymentBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientDeploymentBaseline]: ...


@dataclass
class MemoryLenientDeploymentBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientDeploymentBaseline]
    order: list[str]

    def find(self, code: str) -> LenientDeploymentBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientDeploymentBaseline) -> None:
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

    def list(self) -> list[LenientDeploymentBaseline]:
        out: list[LenientDeploymentBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_deployment_baseline_store() -> LenientDeploymentBaselineStore:
    return MemoryLenientDeploymentBaselineStore(items={}, order=[])


@dataclass
class CachedLenientDeploymentBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientDeploymentBaselineStore
    entries: dict[str, LenientDeploymentBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientDeploymentBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientDeploymentBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientDeploymentBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientDeploymentBaseline]:
        return self.inner.list()


def new_cached_lenient_deployment_baseline_store(
    inner: MemoryLenientDeploymentBaselineStore,
    ttl: int,
    clock: Clock,
) -> LenientDeploymentBaselineStore:
    return CachedLenientDeploymentBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientDeploymentBaselineQuery:
    """Selects lenient deployment baselines. Empty fields match all."""

    segment: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientDeploymentBaseline) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientDeploymentBaseline]) -> list[LenientDeploymentBaseline]:
        matched: list[LenientDeploymentBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_deployment_baselines(
    store: LenientDeploymentBaselineStore,
    query: LenientDeploymentBaselineQuery,
) -> list[LenientDeploymentBaseline]:
    return query.apply(store.list())


class LenientDeploymentBaselineStep(Protocol):
    """One step of the lenient deployment baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientDeploymentBaseline, value: float) -> float: ...


@dataclass
class RoundingLenientDeploymentBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientDeploymentBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLenientDeploymentBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientDeploymentBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapLenientDeploymentBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientDeploymentBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LenientDeploymentBaselineWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: LenientDeploymentBaseline, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class LenientDeploymentBaselineEngine:
    """Runs the lenient deployment baseline steps in order and keeps a trace of each."""

    steps: list[LenientDeploymentBaselineStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientDeploymentBaseline) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientDeploymentBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_deployment_baseline_engine() -> LenientDeploymentBaselineEngine:
    return LenientDeploymentBaselineEngine(
        steps=[RoundingLenientDeploymentBaselineAdjuster(step=0.25), MinimumLenientDeploymentBaselineAdjuster(minimum=17.6), CapLenientDeploymentBaselineAdjuster(cap=37954.0), LenientDeploymentBaselineWeightOffsetAdjuster(weight=0.86)],
        trace=[],
        floor=3.3,
        ceiling=96117.6,
    )


@dataclass
class LenientDeploymentBaselineView:
    """How screens and exports show a lenient deployment baseline."""

    code: str
    title: str
    checksum: str
    weight: str
    rate: str
    duration_minutes: str
    segment_text: str
    notes_text: str
    drift_text: str
    status_label: str


def to_lenient_deployment_baseline_view(item: LenientDeploymentBaseline) -> LenientDeploymentBaselineView:
    return LenientDeploymentBaselineView(
        code=item.code,
        title=item.title,
        checksum=truncate(item.checksum, 120),
        weight=format(item.weight, ".2f"),
        rate=format(item.rate, ".2f"),
        duration_minutes=str(item.duration_minutes),
        segment_text=item.segment,
        notes_text=item.notes,
        drift_text=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_deployment_baseline_views(
    items: list[LenientDeploymentBaseline],
) -> list[LenientDeploymentBaselineView]:
    views: list[LenientDeploymentBaselineView] = []
    for item in items:
        views.append(to_lenient_deployment_baseline_view(item))
    return views


def sum_lenient_deployment_baseline_view(view: LenientDeploymentBaselineView) -> float:
    parsed_weight = float(view.weight)
    parsed_rate = float(view.rate)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_weight + parsed_rate + float(parsed_duration_minutes)


def merge_lenient_deployment_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_lenient_deployment_baseline_code(code: str) -> str:
    """Puts a lenient deployment baseline code in its canonical LDB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LDB-"):
        return clean
    return f"LDB-{clean.replace(' ', '-')}"
