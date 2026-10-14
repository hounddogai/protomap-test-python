"""Weighted join path rollups: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WeightedJoinPathRollupStatus(StrEnum):
    """Where a weighted join path rollup is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedJoinPathRollup:
    """A weighted join path rollup. Its code is unique within a tenant."""

    code: str
    name: str
    partition: str
    approved: bool
    reviewer: str
    attempts: int
    watermark: int
    freshness_hours: int
    retries: int
    status: WeightedJoinPathRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedJoinPathRollupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedJoinPathRollupStatus) -> bool:
        match self.status:
            case WeightedJoinPathRollupStatus.REQUESTED:
                return next_ == WeightedJoinPathRollupStatus.GRANTED or next_ == WeightedJoinPathRollupStatus.EXPIRED
            case WeightedJoinPathRollupStatus.GRANTED:
                return next_ == WeightedJoinPathRollupStatus.REVOKED or next_ == WeightedJoinPathRollupStatus.EXPIRED
            case WeightedJoinPathRollupStatus.REVOKED:
                match next_:
                    case WeightedJoinPathRollupStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedJoinPathRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted join path rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_volume(self) -> float:
        return round(float(self.watermark) - float(self.freshness_hours), 2)

    def copy(self) -> WeightedJoinPathRollup:
        return WeightedJoinPathRollup(
            code=self.code,
            name=self.name,
            partition=self.partition,
            approved=self.approved,
            reviewer=self.reviewer,
            attempts=self.attempts,
            watermark=self.watermark,
            freshness_hours=self.freshness_hours,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_join_path_rollup(code: str, name: str) -> WeightedJoinPathRollup:
    """Starts a weighted join path rollup in status requested."""
    return WeightedJoinPathRollup(
        code=code,
        name=name,
        partition="",
        approved=False,
        reviewer="",
        attempts=0,
        watermark=0,
        freshness_hours=0,
        retries=0,
        status=WeightedJoinPathRollupStatus.REQUESTED,
    )


class WeightedJoinPathRollupRule(Protocol):
    """A rule a weighted join path rollup must pass. Check returns its problems, or none."""

    def check(self, item: WeightedJoinPathRollup) -> list[str]: ...


@dataclass
class WeightedJoinPathRollupRequiredCodeRule:
    message: str

    def check(self, item: WeightedJoinPathRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedJoinPathRollupCodePrefixRule:
    prefix: str

    def check(self, item: WeightedJoinPathRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedJoinPathRollupWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: WeightedJoinPathRollup) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedJoinPathRollupValidator:
    """Runs every rule of a weighted join path rollup."""

    rules: list[WeightedJoinPathRollupRule]

    def validate(self, item: WeightedJoinPathRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedJoinPathRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedJoinPathRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_join_path_rollup_validator() -> WeightedJoinPathRollupValidator:
    return WeightedJoinPathRollupValidator(
        rules=[WeightedJoinPathRollupRequiredCodeRule(message="weighted join path rollup needs an entry"), WeightedJoinPathRollupCodePrefixRule(prefix="OPS"), WeightedJoinPathRollupWatermarkRangeRule(min=32, max=120)],
    )


class WeightedJoinPathRollupStore(Protocol):
    """Keeps weighted join path rollups by code."""

    def find(self, code: str) -> WeightedJoinPathRollup | None: ...

    def save(self, item: WeightedJoinPathRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedJoinPathRollup]: ...


@dataclass
class MemoryWeightedJoinPathRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedJoinPathRollup]
    order: list[str]

    def find(self, code: str) -> WeightedJoinPathRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedJoinPathRollup) -> None:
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

    def list(self) -> list[WeightedJoinPathRollup]:
        out: list[WeightedJoinPathRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_join_path_rollup_store() -> WeightedJoinPathRollupStore:
    return MemoryWeightedJoinPathRollupStore(items={}, order=[])


@dataclass
class CachedWeightedJoinPathRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedJoinPathRollupStore
    entries: dict[str, WeightedJoinPathRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedJoinPathRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedJoinPathRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedJoinPathRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedJoinPathRollup]:
        return self.inner.list()


def new_cached_weighted_join_path_rollup_store(
    inner: MemoryWeightedJoinPathRollupStore,
    ttl: int,
    clock: Clock,
) -> WeightedJoinPathRollupStore:
    return CachedWeightedJoinPathRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedJoinPathRollupQuery:
    """Selects weighted join path rollups. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedJoinPathRollup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedJoinPathRollup]) -> list[WeightedJoinPathRollup]:
        matched: list[WeightedJoinPathRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_join_path_rollups(
    store: WeightedJoinPathRollupStore,
    query: WeightedJoinPathRollupQuery,
) -> list[WeightedJoinPathRollup]:
    return query.apply(store.list())


class WeightedJoinPathRollupStep(Protocol):
    """One step of the weighted join path rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedJoinPathRollup, value: float) -> float: ...


@dataclass
class RoundingWeightedJoinPathRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedJoinPathRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentWeightedJoinPathRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedJoinPathRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedJoinPathRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedJoinPathRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredWeightedJoinPathRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedJoinPathRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedWeightedJoinPathRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedJoinPathRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedJoinPathRollupAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: WeightedJoinPathRollup, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class WeightedJoinPathRollupEngine:
    """Runs the weighted join path rollup steps in order and keeps a trace of each."""

    steps: list[WeightedJoinPathRollupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedJoinPathRollup) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[WeightedJoinPathRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_join_path_rollup_engine(flags: Registry) -> WeightedJoinPathRollupEngine:
    return WeightedJoinPathRollupEngine(
        steps=[RoundingWeightedJoinPathRollupAdjuster(step=1.0), PercentWeightedJoinPathRollupAdjuster(percent=4.4), MinimumWeightedJoinPathRollupAdjuster(minimum=4.5), TieredWeightedJoinPathRollupAdjuster(bounds=[1940.0, 3537.0], rates=[1.04, 1.04]), FlaggedWeightedJoinPathRollupAdjuster(flags=flags, flag="weighted-join-path-rollup-rolling", percent=-5.7), WeightedJoinPathRollupAttemptsOffsetAdjuster(weight=0.73)],
        trace=[],
        floor=2.3,
        ceiling=56427.5,
    )


@dataclass
class WeightedJoinPathRollupView:
    """How screens and exports show a weighted join path rollup."""

    code: str
    name_text: str
    partition: str
    approved_text: str
    reviewer: str
    attempts: str
    watermark: str
    freshness_hours: str
    retries_text: str
    status_label: str


def to_weighted_join_path_rollup_view(item: WeightedJoinPathRollup) -> WeightedJoinPathRollupView:
    return WeightedJoinPathRollupView(
        code=truncate(item.code, 120),
        name_text=truncate(item.name, 40),
        partition=truncate(item.partition, 64),
        approved_text=f"{item.approved}",
        reviewer=item.reviewer,
        attempts=str(item.attempts),
        watermark=str(item.watermark),
        freshness_hours=str(item.freshness_hours),
        retries_text=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_join_path_rollup_views(items: list[WeightedJoinPathRollup]) -> list[WeightedJoinPathRollupView]:
    views: list[WeightedJoinPathRollupView] = []
    for item in items:
        views.append(to_weighted_join_path_rollup_view(item))
    return views


def sum_weighted_join_path_rollup_view(view: WeightedJoinPathRollupView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_watermark = int(view.watermark)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_attempts) + float(parsed_watermark) + float(parsed_freshness_hours)


@dataclass
class WeightedJoinPathRollupDesk:
    """Moves weighted join path rollups through their life cycle and keeps a journal of what it did."""

    store: WeightedJoinPathRollupStore
    validator: WeightedJoinPathRollupValidator
    clock: Clock
    journal: list[str]
    engine: WeightedJoinPathRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted join path rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedJoinPathRollupStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted join path rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedJoinPathRollupStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted join path rollup {code} not found")
        result = self.engine.compute(item)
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


def new_weighted_join_path_rollup_desk(
    store: WeightedJoinPathRollupStore,
    clock: Clock,
    flags: Registry,
) -> WeightedJoinPathRollupDesk:
    return WeightedJoinPathRollupDesk(
        store=store,
        validator=default_weighted_join_path_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_join_path_rollup_engine(flags),
    )


def weighted_join_path_rollup_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_weighted_join_path_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_weighted_join_path_rollup_code(code: str) -> str:
    """Puts a weighted join path rollup code in its canonical WJPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WJPR-"):
        return clean
    return f"WJPR-{clean.replace(' ', '-')}"


def probe_weighted_join_path_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-join-path-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
