"""Regional snapshot tiers: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalSnapshotTierStatus(StrEnum):
    """Where a regional snapshot tier is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalSnapshotTier:
    """One regional snapshot tier, with what the planners need to act on it."""

    code: str
    label: str
    retries: int
    feature_name: str
    ratio: float
    duration_minutes: int
    threshold: float
    status: RegionalSnapshotTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalSnapshotTierStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalSnapshotTierStatus) -> bool:
        match self.status:
            case RegionalSnapshotTierStatus.DRAFT:
                match next_:
                    case RegionalSnapshotTierStatus.PENDING:
                        return True
                return False
            case RegionalSnapshotTierStatus.PENDING:
                return next_ == RegionalSnapshotTierStatus.SUSPENDED
            case RegionalSnapshotTierStatus.ACTIVE:
                return next_ == RegionalSnapshotTierStatus.SUSPENDED or next_ == RegionalSnapshotTierStatus.CLOSED
            case RegionalSnapshotTierStatus.SUSPENDED:
                match next_:
                    case RegionalSnapshotTierStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalSnapshotTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional snapshot tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional snapshot tier'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.retries) * self.ratio, 2)

    def copy(self) -> RegionalSnapshotTier:
        return RegionalSnapshotTier(
            code=self.code,
            label=self.label,
            retries=self.retries,
            feature_name=self.feature_name,
            ratio=self.ratio,
            duration_minutes=self.duration_minutes,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_snapshot_tier(code: str, label: str) -> RegionalSnapshotTier:
    """Starts a regional snapshot tier in status draft."""
    return RegionalSnapshotTier(
        code=code,
        label=label,
        retries=0,
        feature_name="",
        ratio=0.0,
        duration_minutes=0,
        threshold=0.0,
        status=RegionalSnapshotTierStatus.DRAFT,
    )


class RegionalSnapshotTierRule(Protocol):
    """A rule a regional snapshot tier must pass. Check returns its problems, or none."""

    def check(self, item: RegionalSnapshotTier) -> list[str]: ...


@dataclass
class RegionalSnapshotTierAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalSnapshotTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class RegionalSnapshotTierCodeLengthRule:
    max_length: int

    def check(self, item: RegionalSnapshotTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalSnapshotTierCodePrefixRule:
    prefix: str

    def check(self, item: RegionalSnapshotTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalSnapshotTierThresholdRangeRule:
    min: float
    max: float

    def check(self, item: RegionalSnapshotTier) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class RegionalSnapshotTierRatioRangeRule:
    min: float
    max: float

    def check(self, item: RegionalSnapshotTier) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class RegionalSnapshotTierRequiredLabelRule:
    message: str

    def check(self, item: RegionalSnapshotTier) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalSnapshotTierValidator:
    """Runs every rule of a regional snapshot tier."""

    rules: list[RegionalSnapshotTierRule]

    def validate(self, item: RegionalSnapshotTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalSnapshotTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalSnapshotTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_snapshot_tier_validator() -> RegionalSnapshotTierValidator:
    return RegionalSnapshotTierValidator(
        rules=[RegionalSnapshotTierAllowedCodeRule(allowed=["strict", "tiered", "manual"]), RegionalSnapshotTierCodeLengthRule(max_length=80), RegionalSnapshotTierCodePrefixRule(prefix="Q"), RegionalSnapshotTierThresholdRangeRule(min=5.9, max=3737.8), RegionalSnapshotTierRatioRangeRule(min=8.2, max=3727.4), RegionalSnapshotTierRequiredLabelRule(message="regional snapshot tier needs a value")],
    )


class RegionalSnapshotTierStore(Protocol):
    """Keeps regional snapshot tiers by code."""

    def find(self, code: str) -> RegionalSnapshotTier | None: ...

    def save(self, item: RegionalSnapshotTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalSnapshotTier]: ...


@dataclass
class MemoryRegionalSnapshotTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalSnapshotTier]
    order: list[str]

    def find(self, code: str) -> RegionalSnapshotTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalSnapshotTier) -> None:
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

    def list(self) -> list[RegionalSnapshotTier]:
        out: list[RegionalSnapshotTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_snapshot_tier_store() -> RegionalSnapshotTierStore:
    return MemoryRegionalSnapshotTierStore(items={}, order=[])


@dataclass
class CachedRegionalSnapshotTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalSnapshotTierStore
    entries: dict[str, RegionalSnapshotTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalSnapshotTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalSnapshotTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalSnapshotTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalSnapshotTier]:
        return self.inner.list()


def new_cached_regional_snapshot_tier_store(
    inner: MemoryRegionalSnapshotTierStore,
    ttl: int,
    clock: Clock,
) -> RegionalSnapshotTierStore:
    return CachedRegionalSnapshotTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalSnapshotTierQuery:
    """Selects regional snapshot tiers. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalSnapshotTier) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalSnapshotTier]) -> list[RegionalSnapshotTier]:
        matched: list[RegionalSnapshotTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_snapshot_tiers(
    store: RegionalSnapshotTierStore,
    query: RegionalSnapshotTierQuery,
) -> list[RegionalSnapshotTier]:
    return query.apply(store.list())


class RegionalSnapshotTierFactor(Protocol):
    """One step of the regional snapshot tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalSnapshotTier, value: float) -> float: ...


@dataclass
class PercentRegionalSnapshotTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalSnapshotTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRegionalSnapshotTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalSnapshotTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalSnapshotTierRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: RegionalSnapshotTier, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class LabelRegionalSnapshotTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RegionalSnapshotTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRegionalSnapshotTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalSnapshotTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalSnapshotTierEngine:
    """Runs the regional snapshot tier steps in order and keeps a trace of each."""

    steps: list[RegionalSnapshotTierFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalSnapshotTier) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalSnapshotTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_snapshot_tier_engine(flags: Registry) -> RegionalSnapshotTierEngine:
    return RegionalSnapshotTierEngine(
        steps=[PercentRegionalSnapshotTierAdjuster(percent=7.1), FlaggedRegionalSnapshotTierAdjuster(flags=flags, flag="regional-snapshot-tier-batched", percent=-5.4), RegionalSnapshotTierRetriesOffsetAdjuster(weight=1.87), LabelRegionalSnapshotTierAdjuster(factors={"east": 1.3}), CapRegionalSnapshotTierAdjuster(cap=9668.0)],
        trace=[],
        floor=2.0,
        ceiling=35363.7,
    )


@dataclass
class RegionalSnapshotTierReport:
    """Totals of regional snapshot tiers by label."""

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


def build_regional_snapshot_tier_report(
    title: str,
    items: list[RegionalSnapshotTier],
    clock: Clock,
) -> RegionalSnapshotTierReport:
    groups: dict[str, list[RegionalSnapshotTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalSnapshotTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return RegionalSnapshotTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalSnapshotTierDesk:
    """Moves regional snapshot tiers through their life cycle and keeps a journal of what it did."""

    store: RegionalSnapshotTierStore
    validator: RegionalSnapshotTierValidator
    clock: Clock
    journal: list[str]
    engine: RegionalSnapshotTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional snapshot tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalSnapshotTierStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional snapshot tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalSnapshotTierStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional snapshot tier {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_regional_snapshot_tier_desk(
    store: RegionalSnapshotTierStore,
    clock: Clock,
    flags: Registry,
) -> RegionalSnapshotTierDesk:
    return RegionalSnapshotTierDesk(
        store=store,
        validator=default_regional_snapshot_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_snapshot_tier_engine(flags),
    )


def regional_snapshot_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_regional_snapshot_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-snapshot-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_regional_snapshot_tier(score: float) -> str:
    """Names the band a regional snapshot tier score falls in."""
    if score < 4.8:
        return "elevated"
    if score < 15.8:
        return "critical"
    if score < 54.8:
        return "low"
    return "high"
