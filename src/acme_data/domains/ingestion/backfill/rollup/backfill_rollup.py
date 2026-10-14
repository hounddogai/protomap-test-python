"""Backfill rollups: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BackfillRollupStatus(StrEnum):
    """Where a backfill rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BackfillRollup:
    """A backfill rollup. Its code is unique within a tenant."""

    code: str
    title: str
    category: str
    window_days: int
    watermark: int
    ratio: float
    owner_id: str
    visible: bool
    drift: float
    schema_version: int
    status: BackfillRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BackfillRollupStatus) -> bool:
        match self.status:
            case BackfillRollupStatus.DRAFT:
                match next_:
                    case BackfillRollupStatus.PENDING | BackfillRollupStatus.SUSPENDED:
                        return True
                return False
            case BackfillRollupStatus.PENDING:
                match next_:
                    case BackfillRollupStatus.ACTIVE | BackfillRollupStatus.SUSPENDED:
                        return True
                return False
            case BackfillRollupStatus.ACTIVE:
                return next_ == BackfillRollupStatus.SUSPENDED or next_ == BackfillRollupStatus.CLOSED
            case BackfillRollupStatus.SUSPENDED:
                match next_:
                    case BackfillRollupStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_total(self) -> float:
        return round(float(self.watermark) - self.drift, 2)

    def copy(self) -> BackfillRollup:
        return BackfillRollup(
            code=self.code,
            title=self.title,
            category=self.category,
            window_days=self.window_days,
            watermark=self.watermark,
            ratio=self.ratio,
            owner_id=self.owner_id,
            visible=self.visible,
            drift=self.drift,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_backfill_rollup(code: str, title: str) -> BackfillRollup:
    """Starts a backfill rollup in status draft."""
    return BackfillRollup(
        code=code,
        title=title,
        category="",
        window_days=0,
        watermark=0,
        ratio=0.0,
        owner_id="",
        visible=False,
        drift=0.0,
        schema_version=0,
        status=BackfillRollupStatus.DRAFT,
    )


class BackfillRollupRule(Protocol):
    """A rule a backfill rollup must pass. Check returns its problems, or none."""

    def check(self, item: BackfillRollup) -> list[str]: ...


@dataclass
class BackfillRollupRequiredOwnerIdRule:
    message: str

    def check(self, item: BackfillRollup) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillRollupRequiredTitleRule:
    message: str

    def check(self, item: BackfillRollup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillRollupTitleLengthRule:
    max_length: int

    def check(self, item: BackfillRollup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillRollupWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: BackfillRollup) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BackfillRollupRequiredCategoryRule:
    message: str

    def check(self, item: BackfillRollup) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillRollupValidator:
    """Runs every rule of a backfill rollup."""

    rules: list[BackfillRollupRule]

    def validate(self, item: BackfillRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BackfillRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_rollup_validator() -> BackfillRollupValidator:
    return BackfillRollupValidator(
        rules=[BackfillRollupRequiredOwnerIdRule(message="backfill rollup needs an entry"), BackfillRollupRequiredTitleRule(message="backfill rollup needs a value"), BackfillRollupTitleLengthRule(max_length=3600), BackfillRollupWatermarkRangeRule(min=80, max=86400), BackfillRollupRequiredCategoryRule(message="backfill rollup needs this field")],
    )


class BackfillRollupStore(Protocol):
    """Keeps backfill rollups by code."""

    def find(self, code: str) -> BackfillRollup | None: ...

    def save(self, item: BackfillRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillRollup]: ...


@dataclass
class MemoryBackfillRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillRollup]
    order: list[str]

    def find(self, code: str) -> BackfillRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillRollup) -> None:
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

    def list(self) -> list[BackfillRollup]:
        out: list[BackfillRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_rollup_store() -> BackfillRollupStore:
    return MemoryBackfillRollupStore(items={}, order=[])


@dataclass
class CachedBackfillRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillRollupStore
    entries: dict[str, BackfillRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillRollup]:
        return self.inner.list()


def new_cached_backfill_rollup_store(
    inner: MemoryBackfillRollupStore,
    ttl: int,
    clock: Clock,
) -> BackfillRollupStore:
    return CachedBackfillRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillRollupQuery:
    """Selects backfill rollups. Empty fields match all."""

    category: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillRollup) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillRollup]) -> list[BackfillRollup]:
        matched: list[BackfillRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_rollups(store: BackfillRollupStore, query: BackfillRollupQuery) -> list[BackfillRollup]:
    return query.apply(store.list())


class BackfillRollupFactor(Protocol):
    """One step of the backfill rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillRollup, value: float) -> float: ...


@dataclass
class MinimumBackfillRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BackfillRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapBackfillRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BackfillRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedBackfillRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BackfillRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryBackfillRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: BackfillRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentBackfillRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BackfillRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BackfillRollupEngine:
    """Runs the backfill rollup steps in order and keeps a trace of each."""

    steps: list[BackfillRollupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BackfillRollup) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[BackfillRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_backfill_rollup_engine(flags: Registry) -> BackfillRollupEngine:
    return BackfillRollupEngine(
        steps=[MinimumBackfillRollupAdjuster(minimum=22.8), CapBackfillRollupAdjuster(cap=21579.0), FlaggedBackfillRollupAdjuster(flags=flags, flag="backfill-rollup-primary", percent=0.1), CategoryBackfillRollupAdjuster(factors={"central": 0.93}), PercentBackfillRollupAdjuster(percent=-24.3)],
        trace=[],
        floor=4.5,
        ceiling=89786.8,
    )


@dataclass
class BackfillRollupView:
    """How screens and exports show a backfill rollup."""

    code_text: str
    title: str
    category: str
    window_days: str
    watermark_text: str
    ratio: str
    owner_id_text: str
    visible: str
    drift: str
    schema_version_text: str
    status_label: str


def to_backfill_rollup_view(item: BackfillRollup) -> BackfillRollupView:
    return BackfillRollupView(
        code_text=item.code,
        title=item.title,
        category=item.category,
        window_days=str(item.window_days),
        watermark_text=str(item.watermark),
        ratio=format(item.ratio, ".2f"),
        owner_id_text=item.owner_id,
        visible=f"{item.visible}",
        drift=format(item.drift, ".2f"),
        schema_version_text=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_backfill_rollup_views(items: list[BackfillRollup]) -> list[BackfillRollupView]:
    views: list[BackfillRollupView] = []
    for item in items:
        views.append(to_backfill_rollup_view(item))
    return views


def sum_backfill_rollup_view(view: BackfillRollupView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_watermark = int(view.watermark_text)
    parsed_ratio = float(view.ratio)
    return float(parsed_window_days) + float(parsed_watermark) + parsed_ratio


def backfill_rollup_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_backfill_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("backfill-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
