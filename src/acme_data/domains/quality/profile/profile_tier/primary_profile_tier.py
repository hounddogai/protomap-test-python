"""Primary profile tiers: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryProfileTierStatus(StrEnum):
    """Where a primary profile tier is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryProfileTier:
    """A primary profile tier. Its code is unique within a tenant."""

    code: str
    label: str
    starts_at: int
    category: str
    segment: str
    null_ratio: float
    grace_days: int
    checksum: str
    margin: float
    external_ref: str
    window_days: int
    status: PrimaryProfileTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryProfileTierStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryProfileTierStatus) -> bool:
        match self.status:
            case PrimaryProfileTierStatus.DRAFT:
                return next_ == PrimaryProfileTierStatus.PENDING or next_ == PrimaryProfileTierStatus.SUSPENDED
            case PrimaryProfileTierStatus.PENDING:
                match next_:
                    case PrimaryProfileTierStatus.ACTIVE:
                        return True
                return False
            case PrimaryProfileTierStatus.ACTIVE:
                return next_ == PrimaryProfileTierStatus.SUSPENDED or next_ == PrimaryProfileTierStatus.CLOSED
            case PrimaryProfileTierStatus.SUSPENDED:
                match next_:
                    case PrimaryProfileTierStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryProfileTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary profile tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_volume(self) -> float:
        return round(float(self.grace_days) - float(self.starts_at), 2)

    def copy(self) -> PrimaryProfileTier:
        return PrimaryProfileTier(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            category=self.category,
            segment=self.segment,
            null_ratio=self.null_ratio,
            grace_days=self.grace_days,
            checksum=self.checksum,
            margin=self.margin,
            external_ref=self.external_ref,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_primary_profile_tier(code: str, label: str) -> PrimaryProfileTier:
    """Starts a primary profile tier in status draft."""
    return PrimaryProfileTier(
        code=code,
        label=label,
        starts_at=0,
        category="",
        segment="",
        null_ratio=0.0,
        grace_days=0,
        checksum="",
        margin=0.0,
        external_ref="",
        window_days=0,
        status=PrimaryProfileTierStatus.DRAFT,
    )


class PrimaryProfileTierRule(Protocol):
    """A rule a primary profile tier must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryProfileTier) -> list[str]: ...


@dataclass
class PrimaryProfileTierCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryProfileTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryProfileTierRequiredCategoryRule:
    message: str

    def check(self, item: PrimaryProfileTier) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryProfileTierCategoryLengthRule:
    max_length: int

    def check(self, item: PrimaryProfileTier) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryProfileTierGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryProfileTier) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryProfileTierSegmentLengthRule:
    max_length: int

    def check(self, item: PrimaryProfileTier) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryProfileTierValidator:
    """Runs every rule of a primary profile tier."""

    rules: list[PrimaryProfileTierRule]

    def validate(self, item: PrimaryProfileTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryProfileTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryProfileTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_profile_tier_validator() -> PrimaryProfileTierValidator:
    return PrimaryProfileTierValidator(
        rules=[PrimaryProfileTierCodeLengthRule(max_length=120), PrimaryProfileTierRequiredCategoryRule(message="primary profile tier needs this field"), PrimaryProfileTierCategoryLengthRule(max_length=255), PrimaryProfileTierGraceDaysRangeRule(min=255, max=1000), PrimaryProfileTierSegmentLengthRule(max_length=3600)],
    )


class PrimaryProfileTierStore(Protocol):
    """Keeps primary profile tiers by code."""

    def find(self, code: str) -> PrimaryProfileTier | None: ...

    def save(self, item: PrimaryProfileTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryProfileTier]: ...


@dataclass
class MemoryPrimaryProfileTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryProfileTier]
    order: list[str]

    def find(self, code: str) -> PrimaryProfileTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryProfileTier) -> None:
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

    def list(self) -> list[PrimaryProfileTier]:
        out: list[PrimaryProfileTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_profile_tier_store() -> PrimaryProfileTierStore:
    return MemoryPrimaryProfileTierStore(items={}, order=[])


@dataclass
class CachedPrimaryProfileTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryProfileTierStore
    entries: dict[str, PrimaryProfileTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryProfileTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryProfileTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryProfileTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryProfileTier]:
        return self.inner.list()


def new_cached_primary_profile_tier_store(
    inner: MemoryPrimaryProfileTierStore,
    ttl: int,
    clock: Clock,
) -> PrimaryProfileTierStore:
    return CachedPrimaryProfileTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryProfileTierQuery:
    """Selects primary profile tiers. Empty fields match all."""

    category: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryProfileTier) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryProfileTier]) -> list[PrimaryProfileTier]:
        matched: list[PrimaryProfileTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_profile_tiers(
    store: PrimaryProfileTierStore,
    query: PrimaryProfileTierQuery,
) -> list[PrimaryProfileTier]:
    return query.apply(store.list())


class PrimaryProfileTierFactor(Protocol):
    """One step of the primary profile tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryProfileTier, value: float) -> float: ...


@dataclass
class PrimaryProfileTierNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: PrimaryProfileTier, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class MinimumPrimaryProfileTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryProfileTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CategoryPrimaryProfileTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: PrimaryProfileTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPrimaryProfileTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryProfileTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimaryProfileTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryProfileTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryProfileTierEngine:
    """Runs the primary profile tier steps in order and keeps a trace of each."""

    steps: list[PrimaryProfileTierFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryProfileTier) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryProfileTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_profile_tier_engine(flags: Registry) -> PrimaryProfileTierEngine:
    return PrimaryProfileTierEngine(
        steps=[PrimaryProfileTierNullRatioOffsetAdjuster(weight=1.87), MinimumPrimaryProfileTierAdjuster(minimum=14.3), CategoryPrimaryProfileTierAdjuster(factors={"north": 1.35}), FlaggedPrimaryProfileTierAdjuster(flags=flags, flag="primary-profile-tier-batched", percent=5.7), RoundingPrimaryProfileTierAdjuster(step=0.5)],
        trace=[],
        floor=0.6,
        ceiling=51945.9,
    )


@dataclass
class PrimaryProfileTierView:
    """How screens and exports show a primary profile tier."""

    code: str
    label_text: str
    starts_at: str
    category: str
    segment: str
    null_ratio_text: str
    grace_days: str
    checksum: str
    margin: str
    external_ref: str
    window_days_text: str
    status_label: str


def to_primary_profile_tier_view(item: PrimaryProfileTier) -> PrimaryProfileTierView:
    return PrimaryProfileTierView(
        code=item.code,
        label_text=item.label,
        starts_at=str(item.starts_at),
        category=item.category,
        segment=truncate(item.segment, 40),
        null_ratio_text=format(item.null_ratio, ".2f"),
        grace_days=str(item.grace_days),
        checksum=item.checksum,
        margin=format(item.margin, ".2f"),
        external_ref=item.external_ref,
        window_days_text=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_primary_profile_tier_views(items: list[PrimaryProfileTier]) -> list[PrimaryProfileTierView]:
    views: list[PrimaryProfileTierView] = []
    for item in items:
        views.append(to_primary_profile_tier_view(item))
    return views


def sum_primary_profile_tier_view(view: PrimaryProfileTierView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_starts_at) + parsed_null_ratio + float(parsed_grace_days)


@dataclass
class PrimaryProfileTierReport:
    """Totals of primary profile tiers by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_primary_profile_tier_report(
    title: str,
    items: list[PrimaryProfileTier],
    clock: Clock,
) -> PrimaryProfileTierReport:
    groups: dict[str, list[PrimaryProfileTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryProfileTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return PrimaryProfileTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_primary_profile_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_primary_profile_tier_code(code: str) -> str:
    """Puts a primary profile tier code in its canonical PPT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPT-"):
        return clean
    return f"PPT-{clean.replace(' ', '-')}"


def primary_profile_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.74
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
