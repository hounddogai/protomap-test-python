"""Default masking rule snapshots: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class DefaultMaskingRuleSnapshotStatus(StrEnum):
    """Where a default masking rule snapshot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultMaskingRuleSnapshot:
    """One default masking rule snapshot, with what the planners need to act on it."""

    code: str
    title: str
    grace_days: int
    retries: int
    currency: str
    threshold: float
    sample_rate: float
    row_count: int
    description: str
    status: DefaultMaskingRuleSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultMaskingRuleSnapshotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultMaskingRuleSnapshotStatus) -> bool:
        match self.status:
            case DefaultMaskingRuleSnapshotStatus.REQUESTED:
                return next_ == DefaultMaskingRuleSnapshotStatus.GRANTED
            case DefaultMaskingRuleSnapshotStatus.GRANTED:
                match next_:
                    case DefaultMaskingRuleSnapshotStatus.REVOKED | DefaultMaskingRuleSnapshotStatus.EXPIRED:
                        return True
                return False
            case DefaultMaskingRuleSnapshotStatus.REVOKED:
                return next_ == DefaultMaskingRuleSnapshotStatus.EXPIRED
        return False

    def move_to(self, next_: DefaultMaskingRuleSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default masking rule snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default masking rule snapshot'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.retries) * float(self.row_count), 2)

    def copy(self) -> DefaultMaskingRuleSnapshot:
        return DefaultMaskingRuleSnapshot(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            retries=self.retries,
            currency=self.currency,
            threshold=self.threshold,
            sample_rate=self.sample_rate,
            row_count=self.row_count,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_masking_rule_snapshot(code: str, title: str) -> DefaultMaskingRuleSnapshot:
    """Starts a default masking rule snapshot in status requested."""
    return DefaultMaskingRuleSnapshot(
        code=code,
        title=title,
        grace_days=0,
        retries=0,
        currency="",
        threshold=0.0,
        sample_rate=0.0,
        row_count=0,
        description="",
        status=DefaultMaskingRuleSnapshotStatus.REQUESTED,
    )


class DefaultMaskingRuleSnapshotRule(Protocol):
    """A rule a default masking rule snapshot must pass. Check returns its problems, or none."""

    def check(self, item: DefaultMaskingRuleSnapshot) -> list[str]: ...


@dataclass
class DefaultMaskingRuleSnapshotRequiredTitleRule:
    message: str

    def check(self, item: DefaultMaskingRuleSnapshot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultMaskingRuleSnapshotRetriesRangeRule:
    min: int
    max: int

    def check(self, item: DefaultMaskingRuleSnapshot) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class DefaultMaskingRuleSnapshotGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: DefaultMaskingRuleSnapshot) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class DefaultMaskingRuleSnapshotValidator:
    """Runs every rule of a default masking rule snapshot."""

    rules: list[DefaultMaskingRuleSnapshotRule]

    def validate(self, item: DefaultMaskingRuleSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultMaskingRuleSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultMaskingRuleSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_masking_rule_snapshot_validator() -> DefaultMaskingRuleSnapshotValidator:
    return DefaultMaskingRuleSnapshotValidator(
        rules=[DefaultMaskingRuleSnapshotRequiredTitleRule(message="default masking rule snapshot needs this field"), DefaultMaskingRuleSnapshotRetriesRangeRule(min=16, max=86400), DefaultMaskingRuleSnapshotGraceDaysRangeRule(min=120, max=1000)],
    )


class DefaultMaskingRuleSnapshotStore(Protocol):
    """Keeps default masking rule snapshots by code."""

    def find(self, code: str) -> DefaultMaskingRuleSnapshot | None: ...

    def save(self, item: DefaultMaskingRuleSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultMaskingRuleSnapshot]: ...


@dataclass
class MemoryDefaultMaskingRuleSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultMaskingRuleSnapshot]
    order: list[str]

    def find(self, code: str) -> DefaultMaskingRuleSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultMaskingRuleSnapshot) -> None:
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

    def list(self) -> list[DefaultMaskingRuleSnapshot]:
        out: list[DefaultMaskingRuleSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_masking_rule_snapshot_store() -> DefaultMaskingRuleSnapshotStore:
    return MemoryDefaultMaskingRuleSnapshotStore(items={}, order=[])


@dataclass
class CachedDefaultMaskingRuleSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultMaskingRuleSnapshotStore
    entries: dict[str, DefaultMaskingRuleSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultMaskingRuleSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultMaskingRuleSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultMaskingRuleSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultMaskingRuleSnapshot]:
        return self.inner.list()


def new_cached_default_masking_rule_snapshot_store(
    inner: MemoryDefaultMaskingRuleSnapshotStore,
    ttl: int,
    clock: Clock,
) -> DefaultMaskingRuleSnapshotStore:
    return CachedDefaultMaskingRuleSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultMaskingRuleSnapshotQuery:
    """Selects default masking rule snapshots. Empty fields match all."""

    title: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultMaskingRuleSnapshot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultMaskingRuleSnapshot]) -> list[DefaultMaskingRuleSnapshot]:
        matched: list[DefaultMaskingRuleSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_masking_rule_snapshots(
    store: DefaultMaskingRuleSnapshotStore,
    query: DefaultMaskingRuleSnapshotQuery,
) -> list[DefaultMaskingRuleSnapshot]:
    return query.apply(store.list())


class DefaultMaskingRuleSnapshotAdjuster(Protocol):
    """One step of the default masking rule snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultMaskingRuleSnapshot, value: float) -> float: ...


@dataclass
class TitleDefaultMaskingRuleSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DefaultMaskingRuleSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDefaultMaskingRuleSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultMaskingRuleSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultMaskingRuleSnapshotSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: DefaultMaskingRuleSnapshot, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class FlaggedDefaultMaskingRuleSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultMaskingRuleSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultMaskingRuleSnapshotEngine:
    """Runs the default masking rule snapshot steps in order and keeps a trace of each."""

    steps: list[DefaultMaskingRuleSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultMaskingRuleSnapshot) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultMaskingRuleSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_masking_rule_snapshot_engine(flags: Registry) -> DefaultMaskingRuleSnapshotEngine:
    return DefaultMaskingRuleSnapshotEngine(
        steps=[TitleDefaultMaskingRuleSnapshotAdjuster(factors={"central": 0.77}), RoundingDefaultMaskingRuleSnapshotAdjuster(step=0.05), DefaultMaskingRuleSnapshotSampleRateOffsetAdjuster(weight=1.87), FlaggedDefaultMaskingRuleSnapshotAdjuster(flags=flags, flag="default-masking-rule-snapshot-batched", percent=-2.2)],
        trace=[],
        floor=1.8,
        ceiling=14478.5,
    )


@dataclass
class DefaultMaskingRuleSnapshotView:
    """How screens and exports show a default masking rule snapshot."""

    code: str
    title: str
    grace_days_text: str
    retries: str
    currency: str
    threshold: str
    sample_rate: str
    row_count_text: str
    description: str
    status_label: str


def to_default_masking_rule_snapshot_view(item: DefaultMaskingRuleSnapshot) -> DefaultMaskingRuleSnapshotView:
    return DefaultMaskingRuleSnapshotView(
        code=item.code,
        title=truncate(item.title, 80),
        grace_days_text=str(item.grace_days),
        retries=str(item.retries),
        currency=item.currency,
        threshold=format(item.threshold, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        row_count_text=str(item.row_count),
        description=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_default_masking_rule_snapshot_views(
    items: list[DefaultMaskingRuleSnapshot],
) -> list[DefaultMaskingRuleSnapshotView]:
    views: list[DefaultMaskingRuleSnapshotView] = []
    for item in items:
        views.append(to_default_masking_rule_snapshot_view(item))
    return views


def sum_default_masking_rule_snapshot_view(view: DefaultMaskingRuleSnapshotView) -> float:
    parsed_grace_days = int(view.grace_days_text)
    parsed_retries = int(view.retries)
    parsed_threshold = float(view.threshold)
    return float(parsed_grace_days) + float(parsed_retries) + parsed_threshold


def default_masking_rule_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_masking_rule_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_default_masking_rule_snapshot(score: float) -> str:
    """Names the band a default masking rule snapshot score falls in."""
    if score < 81.0:
        return "minimal"
    if score < 95.3:
        return "high"
    return "watch"
