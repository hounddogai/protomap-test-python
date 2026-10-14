"""Manual replay thresholds: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualReplayThresholdStatus(StrEnum):
    """Where a manual replay threshold is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualReplayThreshold:
    """One manual replay threshold, with what the planners need to act on it."""

    code: str
    title: str
    sample_rate: float
    watermark: int
    reviewer: str
    region: str
    status: ManualReplayThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualReplayThresholdStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualReplayThresholdStatus) -> bool:
        match self.status:
            case ManualReplayThresholdStatus.OPEN:
                return next_ == ManualReplayThresholdStatus.RESOLVED
            case ManualReplayThresholdStatus.IN_REVIEW:
                return next_ == ManualReplayThresholdStatus.REOPENED or next_ == ManualReplayThresholdStatus.ARCHIVED
            case ManualReplayThresholdStatus.RESOLVED:
                return next_ == ManualReplayThresholdStatus.ARCHIVED
            case ManualReplayThresholdStatus.REOPENED:
                match next_:
                    case ManualReplayThresholdStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualReplayThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual replay threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_exposure(self) -> float:
        return round(float(self.watermark) - self.sample_rate, 2)

    def copy(self) -> ManualReplayThreshold:
        return ManualReplayThreshold(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            watermark=self.watermark,
            reviewer=self.reviewer,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_manual_replay_threshold(code: str, title: str) -> ManualReplayThreshold:
    """Starts a manual replay threshold in status open."""
    return ManualReplayThreshold(
        code=code,
        title=title,
        sample_rate=0.0,
        watermark=0,
        reviewer="",
        region="",
        status=ManualReplayThresholdStatus.OPEN,
    )


class ManualReplayThresholdRule(Protocol):
    """A rule a manual replay threshold must pass. Check returns its problems, or none."""

    def check(self, item: ManualReplayThreshold) -> list[str]: ...


@dataclass
class ManualReplayThresholdRequiredReviewerRule:
    message: str

    def check(self, item: ManualReplayThreshold) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualReplayThresholdRequiredTitleRule:
    message: str

    def check(self, item: ManualReplayThreshold) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualReplayThresholdCodePrefixRule:
    prefix: str

    def check(self, item: ManualReplayThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualReplayThresholdCodeLengthRule:
    max_length: int

    def check(self, item: ManualReplayThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualReplayThresholdAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualReplayThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class ManualReplayThresholdWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: ManualReplayThreshold) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualReplayThresholdValidator:
    """Runs every rule of a manual replay threshold."""

    rules: list[ManualReplayThresholdRule]

    def validate(self, item: ManualReplayThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualReplayThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualReplayThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_replay_threshold_validator() -> ManualReplayThresholdValidator:
    return ManualReplayThresholdValidator(
        rules=[ManualReplayThresholdRequiredReviewerRule(message="manual replay threshold needs a value"), ManualReplayThresholdRequiredTitleRule(message="manual replay threshold needs an entry"), ManualReplayThresholdCodePrefixRule(prefix="X"), ManualReplayThresholdCodeLengthRule(max_length=32), ManualReplayThresholdAllowedCodeRule(allowed=["tiered", "seasonal", "fallback"]), ManualReplayThresholdWatermarkRangeRule(min=16, max=32)],
    )


class ManualReplayThresholdStore(Protocol):
    """Keeps manual replay thresholds by code."""

    def find(self, code: str) -> ManualReplayThreshold | None: ...

    def save(self, item: ManualReplayThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualReplayThreshold]: ...


@dataclass
class MemoryManualReplayThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualReplayThreshold]
    order: list[str]

    def find(self, code: str) -> ManualReplayThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualReplayThreshold) -> None:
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

    def list(self) -> list[ManualReplayThreshold]:
        out: list[ManualReplayThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_replay_threshold_store() -> ManualReplayThresholdStore:
    return MemoryManualReplayThresholdStore(items={}, order=[])


@dataclass
class CachedManualReplayThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualReplayThresholdStore
    entries: dict[str, ManualReplayThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualReplayThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualReplayThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualReplayThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualReplayThreshold]:
        return self.inner.list()


def new_cached_manual_replay_threshold_store(
    inner: MemoryManualReplayThresholdStore,
    ttl: int,
    clock: Clock,
) -> ManualReplayThresholdStore:
    return CachedManualReplayThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualReplayThresholdQuery:
    """Selects manual replay thresholds. Empty fields match all."""

    region: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualReplayThreshold) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualReplayThreshold]) -> list[ManualReplayThreshold]:
        matched: list[ManualReplayThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_replay_thresholds(
    store: ManualReplayThresholdStore,
    query: ManualReplayThresholdQuery,
) -> list[ManualReplayThreshold]:
    return query.apply(store.list())


class ManualReplayThresholdModifier(Protocol):
    """One step of the manual replay threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualReplayThreshold, value: float) -> float: ...


@dataclass
class RoundingManualReplayThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualReplayThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredManualReplayThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualReplayThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentManualReplayThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualReplayThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionManualReplayThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ManualReplayThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedManualReplayThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualReplayThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualReplayThresholdEngine:
    """Runs the manual replay threshold steps in order and keeps a trace of each."""

    steps: list[ManualReplayThresholdModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualReplayThreshold) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualReplayThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_replay_threshold_engine(flags: Registry) -> ManualReplayThresholdEngine:
    return ManualReplayThresholdEngine(
        steps=[RoundingManualReplayThresholdAdjuster(step=0.5), TieredManualReplayThresholdAdjuster(bounds=[1995.0, 5833.0, 8199.0], rates=[0.94, 1.01, 1.05]), PercentManualReplayThresholdAdjuster(percent=14.4), RegionManualReplayThresholdAdjuster(factors={"online": 1.06, "east": 1.28, "west": 1.34}), FlaggedManualReplayThresholdAdjuster(flags=flags, flag="manual-replay-threshold-default", percent=1.3)],
        trace=[],
        floor=2.7,
        ceiling=95104.4,
    )


@dataclass
class ManualReplayThresholdReport:
    """Totals of manual replay thresholds by region."""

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


def build_manual_replay_threshold_report(
    title: str,
    items: list[ManualReplayThreshold],
    clock: Clock,
) -> ManualReplayThresholdReport:
    groups: dict[str, list[ManualReplayThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualReplayThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return ManualReplayThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualReplayThresholdManager:
    """Moves manual replay thresholds through their life cycle and keeps a journal of what it did."""

    store: ManualReplayThresholdStore
    validator: ManualReplayThresholdValidator
    clock: Clock
    journal: list[str]
    engine: ManualReplayThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual replay threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualReplayThresholdStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual replay threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualReplayThresholdStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual replay threshold {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_manual_replay_threshold_manager(
    store: ManualReplayThresholdStore,
    clock: Clock,
    flags: Registry,
) -> ManualReplayThresholdManager:
    return ManualReplayThresholdManager(
        store=store,
        validator=default_manual_replay_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_replay_threshold_engine(flags),
    )


def merge_manual_replay_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_replay_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57437.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57437.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_replay_threshold_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def manual_replay_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
