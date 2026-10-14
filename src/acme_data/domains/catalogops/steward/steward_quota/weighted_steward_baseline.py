"""Weighted steward baselines: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.record_item.global_steward_window import GlobalStewardWindow
from acme_data.domains.catalogops.steward.record_item.strict_steward_record import classify_strict_steward_record
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class WeightedStewardBaselineStatus(StrEnum):
    """Where a weighted steward baseline is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedStewardBaseline:
    """A weighted steward baseline. Its code is unique within a tenant."""

    code: str
    name: str
    visible: bool
    channel: str
    score: float
    drift: float
    status: WeightedStewardBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedStewardBaselineStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedStewardBaselineStatus) -> bool:
        match self.status:
            case WeightedStewardBaselineStatus.IDLE:
                match next_:
                    case WeightedStewardBaselineStatus.DRAINING | WeightedStewardBaselineStatus.STOPPED:
                        return True
                return False
            case WeightedStewardBaselineStatus.WARMING:
                return next_ == WeightedStewardBaselineStatus.READY or next_ == WeightedStewardBaselineStatus.DRAINING
            case WeightedStewardBaselineStatus.READY:
                return next_ == WeightedStewardBaselineStatus.STOPPED
            case WeightedStewardBaselineStatus.DRAINING:
                match next_:
                    case WeightedStewardBaselineStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedStewardBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted steward baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_total(self) -> float:
        return round(self.score * self.drift, 2)

    def copy(self) -> WeightedStewardBaseline:
        return WeightedStewardBaseline(
            code=self.code,
            name=self.name,
            visible=self.visible,
            channel=self.channel,
            score=self.score,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_weighted_steward_baseline(code: str, name: str) -> WeightedStewardBaseline:
    """Starts a weighted steward baseline in status idle."""
    return WeightedStewardBaseline(
        code=code,
        name=name,
        visible=False,
        channel="",
        score=0.0,
        drift=0.0,
        status=WeightedStewardBaselineStatus.IDLE,
    )


class WeightedStewardBaselineRule(Protocol):
    """A rule a weighted steward baseline must pass. Check returns its problems, or none."""

    def check(self, item: WeightedStewardBaseline) -> list[str]: ...


@dataclass
class WeightedStewardBaselineNameLengthRule:
    max_length: int

    def check(self, item: WeightedStewardBaseline) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedStewardBaselineChannelLengthRule:
    max_length: int

    def check(self, item: WeightedStewardBaseline) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedStewardBaselineVisibleGuardRule:
    limit: float

    def check(self, item: WeightedStewardBaseline) -> list[str]:
        if item.visible and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while visible"]
        return []


@dataclass
class WeightedStewardBaselineCodeLengthRule:
    max_length: int

    def check(self, item: WeightedStewardBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedStewardBaselineValidator:
    """Runs every rule of a weighted steward baseline."""

    rules: list[WeightedStewardBaselineRule]

    def validate(self, item: WeightedStewardBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedStewardBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedStewardBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_steward_baseline_validator() -> WeightedStewardBaselineValidator:
    return WeightedStewardBaselineValidator(
        rules=[WeightedStewardBaselineNameLengthRule(max_length=64), WeightedStewardBaselineChannelLengthRule(max_length=1000), WeightedStewardBaselineVisibleGuardRule(limit=3.2), WeightedStewardBaselineCodeLengthRule(max_length=32)],
    )


class WeightedStewardBaselineStore(Protocol):
    """Keeps weighted steward baselines by code."""

    def find(self, code: str) -> WeightedStewardBaseline | None: ...

    def save(self, item: WeightedStewardBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedStewardBaseline]: ...


@dataclass
class MemoryWeightedStewardBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedStewardBaseline]
    order: list[str]

    def find(self, code: str) -> WeightedStewardBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedStewardBaseline) -> None:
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

    def list(self) -> list[WeightedStewardBaseline]:
        out: list[WeightedStewardBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_steward_baseline_store() -> WeightedStewardBaselineStore:
    return MemoryWeightedStewardBaselineStore(items={}, order=[])


@dataclass
class CachedWeightedStewardBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedStewardBaselineStore
    entries: dict[str, WeightedStewardBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedStewardBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedStewardBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedStewardBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedStewardBaseline]:
        return self.inner.list()


def new_cached_weighted_steward_baseline_store(
    inner: MemoryWeightedStewardBaselineStore,
    ttl: int,
    clock: Clock,
) -> WeightedStewardBaselineStore:
    return CachedWeightedStewardBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedStewardBaselineQuery:
    """Selects weighted steward baselines. Empty fields match all."""

    channel: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedStewardBaseline) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedStewardBaseline]) -> list[WeightedStewardBaseline]:
        matched: list[WeightedStewardBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_steward_baselines(
    store: WeightedStewardBaselineStore,
    query: WeightedStewardBaselineQuery,
) -> list[WeightedStewardBaseline]:
    return query.apply(store.list())


class WeightedStewardBaselineAdjuster(Protocol):
    """One step of the weighted steward baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedStewardBaseline, value: float) -> float: ...


@dataclass
class RoundingWeightedStewardBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedStewardBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapWeightedStewardBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedStewardBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedStewardBaselineDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: WeightedStewardBaseline, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class FlaggedWeightedStewardBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedStewardBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedStewardBaselineEngine:
    """Runs the weighted steward baseline steps in order and keeps a trace of each."""

    steps: list[WeightedStewardBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedStewardBaseline) -> float:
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

    def evaluate_all(self, items: list[WeightedStewardBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_steward_baseline_engine(flags: Registry) -> WeightedStewardBaselineEngine:
    return WeightedStewardBaselineEngine(
        steps=[RoundingWeightedStewardBaselineAdjuster(step=0.25), CapWeightedStewardBaselineAdjuster(cap=8301.0), WeightedStewardBaselineDriftOffsetAdjuster(weight=0.07), FlaggedWeightedStewardBaselineAdjuster(flags=flags, flag="weighted-steward-baseline-primary", percent=-0.6)],
        trace=[],
        floor=1.1,
        ceiling=37780.8,
    )


@dataclass
class WeightedStewardBaselineView:
    """How screens and exports show a weighted steward baseline."""

    code_text: str
    name: str
    visible: str
    channel: str
    score: str
    drift: str
    status_label: str


def to_weighted_steward_baseline_view(item: WeightedStewardBaseline) -> WeightedStewardBaselineView:
    return WeightedStewardBaselineView(
        code_text=truncate(item.code, 40),
        name=truncate(item.name, 80),
        visible=f"{item.visible}",
        channel=item.channel,
        score=format(item.score, ".2f"),
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_steward_baseline_views(items: list[WeightedStewardBaseline]) -> list[WeightedStewardBaselineView]:
    views: list[WeightedStewardBaselineView] = []
    for item in items:
        views.append(to_weighted_steward_baseline_view(item))
    return views


def sum_weighted_steward_baseline_view(view: WeightedStewardBaselineView) -> float:
    parsed_score = float(view.score)
    parsed_drift = float(view.drift)
    return parsed_score + parsed_drift


def normalize_weighted_steward_baseline_code(code: str) -> str:
    """Puts a weighted steward baseline code in its canonical WSB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WSB-"):
        return clean
    return f"WSB-{clean.replace(' ', '-')}"


def weighted_steward_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_steward_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def merge_weighted_steward_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_global_steward_windows_for_baseline(items: list[GlobalStewardWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_weighted_steward_baselines_from_window(
    items: list[GlobalStewardWindow],
) -> list[WeightedStewardBaseline]:
    out: list[WeightedStewardBaseline] = []
    for item in items:
        derived = new_weighted_steward_baseline(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_weighted_steward_baseline(item: WeightedStewardBaseline) -> str:
    return classify_strict_steward_record(item.projected_total())
