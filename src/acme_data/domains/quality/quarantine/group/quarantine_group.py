"""Quarantine groups: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QuarantineGroupStatus(StrEnum):
    """Where a quarantine group is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class QuarantineGroup:
    """A quarantine group as the quarantine team keeps it."""

    code: str
    label: str
    currency: str
    threshold: float
    schema_version: int
    window_days: int
    watermark: int
    visible: bool
    discount: float
    status: QuarantineGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineGroupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: QuarantineGroupStatus) -> bool:
        match self.status:
            case QuarantineGroupStatus.OPEN:
                match next_:
                    case QuarantineGroupStatus.RESOLVED:
                        return True
                return False
            case QuarantineGroupStatus.IN_REVIEW:
                match next_:
                    case QuarantineGroupStatus.REOPENED:
                        return True
                return False
            case QuarantineGroupStatus.RESOLVED:
                match next_:
                    case QuarantineGroupStatus.REOPENED:
                        return True
                return False
            case QuarantineGroupStatus.REOPENED:
                match next_:
                    case QuarantineGroupStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: QuarantineGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'quarantine group'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.schema_version) - float(self.window_days), 2)

    def copy(self) -> QuarantineGroup:
        return QuarantineGroup(
            code=self.code,
            label=self.label,
            currency=self.currency,
            threshold=self.threshold,
            schema_version=self.schema_version,
            window_days=self.window_days,
            watermark=self.watermark,
            visible=self.visible,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_quarantine_group(code: str, label: str) -> QuarantineGroup:
    """Starts a quarantine group in status open."""
    return QuarantineGroup(
        code=code,
        label=label,
        currency="",
        threshold=0.0,
        schema_version=0,
        window_days=0,
        watermark=0,
        visible=False,
        discount=0.0,
        status=QuarantineGroupStatus.OPEN,
    )


class QuarantineGroupRule(Protocol):
    """A rule a quarantine group must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineGroup) -> list[str]: ...


@dataclass
class QuarantineGroupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: QuarantineGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class QuarantineGroupCodeLengthRule:
    max_length: int

    def check(self, item: QuarantineGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineGroupWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineGroup) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineGroupRequiredLabelRule:
    message: str

    def check(self, item: QuarantineGroup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineGroupValidator:
    """Runs every rule of a quarantine group."""

    rules: list[QuarantineGroupRule]

    def validate(self, item: QuarantineGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QuarantineGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_group_validator() -> QuarantineGroupValidator:
    return QuarantineGroupValidator(
        rules=[QuarantineGroupAllowedCodeRule(allowed=["capped"]), QuarantineGroupCodeLengthRule(max_length=64), QuarantineGroupWatermarkRangeRule(min=120, max=120), QuarantineGroupRequiredLabelRule(message="quarantine group needs this field")],
    )


class QuarantineGroupStore(Protocol):
    """Keeps quarantine groups by code."""

    def find(self, code: str) -> QuarantineGroup | None: ...

    def save(self, item: QuarantineGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineGroup]: ...


@dataclass
class MemoryQuarantineGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineGroup]
    order: list[str]

    def find(self, code: str) -> QuarantineGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineGroup) -> None:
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

    def list(self) -> list[QuarantineGroup]:
        out: list[QuarantineGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_group_store() -> QuarantineGroupStore:
    return MemoryQuarantineGroupStore(items={}, order=[])


@dataclass
class CachedQuarantineGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineGroupStore
    entries: dict[str, QuarantineGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineGroup]:
        return self.inner.list()


def new_cached_quarantine_group_store(
    inner: MemoryQuarantineGroupStore,
    ttl: int,
    clock: Clock,
) -> QuarantineGroupStore:
    return CachedQuarantineGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QuarantineGroupQuery:
    """Selects quarantine groups. Empty fields match all."""

    label: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineGroup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineGroup]) -> list[QuarantineGroup]:
        matched: list[QuarantineGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_groups(store: QuarantineGroupStore, query: QuarantineGroupQuery) -> list[QuarantineGroup]:
    return query.apply(store.list())


class QuarantineGroupModifier(Protocol):
    """One step of the quarantine group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineGroup, value: float) -> float: ...


@dataclass
class PercentQuarantineGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QuarantineGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QuarantineGroupWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: QuarantineGroup, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class TieredQuarantineGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QuarantineGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumQuarantineGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QuarantineGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class QuarantineGroupEngine:
    """Runs the quarantine group steps in order and keeps a trace of each."""

    steps: list[QuarantineGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QuarantineGroup) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QuarantineGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_quarantine_group_engine() -> QuarantineGroupEngine:
    return QuarantineGroupEngine(
        steps=[PercentQuarantineGroupAdjuster(percent=-0.5), QuarantineGroupWatermarkOffsetAdjuster(weight=1.18), TieredQuarantineGroupAdjuster(bounds=[3636.0, 3752.0, 6270.0, 8551.0], rates=[0.85, 1.0, 0.82, 0.86]), MinimumQuarantineGroupAdjuster(minimum=22.6)],
        trace=[],
        floor=2.8,
        ceiling=41739.6,
    )


@dataclass
class QuarantineGroupReport:
    """Totals of quarantine groups by label."""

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


def build_quarantine_group_report(title: str, items: list[QuarantineGroup], clock: Clock) -> QuarantineGroupReport:
    groups: dict[str, list[QuarantineGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QuarantineGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return QuarantineGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_quarantine_group(score: float) -> str:
    """Names the band a quarantine group score falls in."""
    if score < 43.3:
        return "minimal"
    if score < 96.3:
        return "high"
    return "low"


def probe_quarantine_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("quarantine-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
