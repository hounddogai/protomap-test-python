"""Default partition plan rollups: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultPartitionPlanRollupStatus(StrEnum):
    """Where a default partition plan rollup is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DefaultPartitionPlanRollup:
    """A default partition plan rollup. Its code is unique within a tenant."""

    code: str
    label: str
    timezone: str
    rate: float
    score: float
    bytes_scanned: int
    status: DefaultPartitionPlanRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultPartitionPlanRollupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DefaultPartitionPlanRollupStatus) -> bool:
        match self.status:
            case DefaultPartitionPlanRollupStatus.NEW:
                return next_ == DefaultPartitionPlanRollupStatus.RUNNING or next_ == DefaultPartitionPlanRollupStatus.DONE
            case DefaultPartitionPlanRollupStatus.QUEUED:
                match next_:
                    case DefaultPartitionPlanRollupStatus.DONE | DefaultPartitionPlanRollupStatus.FAILED:
                        return True
                return False
            case DefaultPartitionPlanRollupStatus.RUNNING:
                match next_:
                    case DefaultPartitionPlanRollupStatus.DONE | DefaultPartitionPlanRollupStatus.FAILED:
                        return True
                return False
            case DefaultPartitionPlanRollupStatus.DONE:
                match next_:
                    case DefaultPartitionPlanRollupStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultPartitionPlanRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default partition plan rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_load(self) -> float:
        return round(float(self.bytes_scanned) - self.rate, 2)

    def copy(self) -> DefaultPartitionPlanRollup:
        return DefaultPartitionPlanRollup(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            rate=self.rate,
            score=self.score,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_partition_plan_rollup(code: str, label: str) -> DefaultPartitionPlanRollup:
    """Starts a default partition plan rollup in status new."""
    return DefaultPartitionPlanRollup(
        code=code,
        label=label,
        timezone="",
        rate=0.0,
        score=0.0,
        bytes_scanned=0,
        status=DefaultPartitionPlanRollupStatus.NEW,
    )


class DefaultPartitionPlanRollupRule(Protocol):
    """A rule a default partition plan rollup must pass. Check returns its problems, or none."""

    def check(self, item: DefaultPartitionPlanRollup) -> list[str]: ...


@dataclass
class DefaultPartitionPlanRollupAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: DefaultPartitionPlanRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is duplicated"]
        return []


@dataclass
class DefaultPartitionPlanRollupCodeLengthRule:
    max_length: int

    def check(self, item: DefaultPartitionPlanRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultPartitionPlanRollupRequiredCodeRule:
    message: str

    def check(self, item: DefaultPartitionPlanRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultPartitionPlanRollupScoreRangeRule:
    min: float
    max: float

    def check(self, item: DefaultPartitionPlanRollup) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class DefaultPartitionPlanRollupRequiredTimezoneRule:
    message: str

    def check(self, item: DefaultPartitionPlanRollup) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultPartitionPlanRollupValidator:
    """Runs every rule of a default partition plan rollup."""

    rules: list[DefaultPartitionPlanRollupRule]

    def validate(self, item: DefaultPartitionPlanRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultPartitionPlanRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultPartitionPlanRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_partition_plan_rollup_validator() -> DefaultPartitionPlanRollupValidator:
    return DefaultPartitionPlanRollupValidator(
        rules=[DefaultPartitionPlanRollupAllowedTimezoneRule(allowed=["manual", "default", "legacy"]), DefaultPartitionPlanRollupCodeLengthRule(max_length=80), DefaultPartitionPlanRollupRequiredCodeRule(message="default partition plan rollup needs a value"), DefaultPartitionPlanRollupScoreRangeRule(min=1.0, max=4338.7), DefaultPartitionPlanRollupRequiredTimezoneRule(message="default partition plan rollup needs a value")],
    )


class DefaultPartitionPlanRollupStore(Protocol):
    """Keeps default partition plan rollups by code."""

    def find(self, code: str) -> DefaultPartitionPlanRollup | None: ...

    def save(self, item: DefaultPartitionPlanRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultPartitionPlanRollup]: ...


@dataclass
class MemoryDefaultPartitionPlanRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultPartitionPlanRollup]
    order: list[str]

    def find(self, code: str) -> DefaultPartitionPlanRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultPartitionPlanRollup) -> None:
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

    def list(self) -> list[DefaultPartitionPlanRollup]:
        out: list[DefaultPartitionPlanRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_partition_plan_rollup_store() -> DefaultPartitionPlanRollupStore:
    return MemoryDefaultPartitionPlanRollupStore(items={}, order=[])


@dataclass
class CachedDefaultPartitionPlanRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultPartitionPlanRollupStore
    entries: dict[str, DefaultPartitionPlanRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultPartitionPlanRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultPartitionPlanRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultPartitionPlanRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultPartitionPlanRollup]:
        return self.inner.list()


def new_cached_default_partition_plan_rollup_store(
    inner: MemoryDefaultPartitionPlanRollupStore,
    ttl: int,
    clock: Clock,
) -> DefaultPartitionPlanRollupStore:
    return CachedDefaultPartitionPlanRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultPartitionPlanRollupQuery:
    """Selects default partition plan rollups. Empty fields match all."""

    label: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultPartitionPlanRollup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultPartitionPlanRollup]) -> list[DefaultPartitionPlanRollup]:
        matched: list[DefaultPartitionPlanRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_partition_plan_rollups(
    store: DefaultPartitionPlanRollupStore,
    query: DefaultPartitionPlanRollupQuery,
) -> list[DefaultPartitionPlanRollup]:
    return query.apply(store.list())


class DefaultPartitionPlanRollupStep(Protocol):
    """One step of the default partition plan rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultPartitionPlanRollup, value: float) -> float: ...


@dataclass
class LabelDefaultPartitionPlanRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: DefaultPartitionPlanRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultPartitionPlanRollupBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: DefaultPartitionPlanRollup, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class MinimumDefaultPartitionPlanRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultPartitionPlanRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredDefaultPartitionPlanRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultPartitionPlanRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultPartitionPlanRollupEngine:
    """Runs the default partition plan rollup steps in order and keeps a trace of each."""

    steps: list[DefaultPartitionPlanRollupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultPartitionPlanRollup) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultPartitionPlanRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_partition_plan_rollup_engine() -> DefaultPartitionPlanRollupEngine:
    return DefaultPartitionPlanRollupEngine(
        steps=[LabelDefaultPartitionPlanRollupAdjuster(factors={"north": 1.32}), DefaultPartitionPlanRollupBytesScannedOffsetAdjuster(weight=0.29), MinimumDefaultPartitionPlanRollupAdjuster(minimum=47.7), TieredDefaultPartitionPlanRollupAdjuster(bounds=[3310.0, 3922.0], rates=[0.95, 1.08])],
        trace=[],
        floor=4.0,
        ceiling=64183.2,
    )


@dataclass
class DefaultPartitionPlanRollupView:
    """How screens and exports show a default partition plan rollup."""

    code: str
    label: str
    timezone: str
    rate_text: str
    score: str
    bytes_scanned: str
    status_label: str


def to_default_partition_plan_rollup_view(item: DefaultPartitionPlanRollup) -> DefaultPartitionPlanRollupView:
    return DefaultPartitionPlanRollupView(
        code=item.code,
        label=item.label,
        timezone=item.timezone,
        rate_text=format(item.rate, ".2f"),
        score=format(item.score, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_default_partition_plan_rollup_views(
    items: list[DefaultPartitionPlanRollup],
) -> list[DefaultPartitionPlanRollupView]:
    views: list[DefaultPartitionPlanRollupView] = []
    for item in items:
        views.append(to_default_partition_plan_rollup_view(item))
    return views


def sum_default_partition_plan_rollup_view(view: DefaultPartitionPlanRollupView) -> float:
    parsed_rate = float(view.rate_text)
    parsed_score = float(view.score)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return parsed_rate + parsed_score + float(parsed_bytes_scanned)


def merge_default_partition_plan_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_default_partition_plan_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-partition-plan-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_default_partition_plan_rollup(score: float) -> str:
    """Names the band a default partition plan rollup score falls in."""
    if score < 42.5:
        return "elevated"
    if score < 42.9:
        return "watch"
    if score < 51.6:
        return "critical"
    return "low"


def normalize_default_partition_plan_rollup_code(code: str) -> str:
    """Puts a default partition plan rollup code in its canonical DPPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DPPR-"):
        return clean
    return f"DPPR-{clean.replace(' ', '-')}"
