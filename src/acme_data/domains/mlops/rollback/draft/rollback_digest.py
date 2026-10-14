"""Rollback digests: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.score.regional_rollback_score import regional_rollback_score_weight
from acme_data.domains.mlops.rollback.score.scheduled_rollback_rollup import ScheduledRollbackRollup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class RollbackDigestStatus(StrEnum):
    """Where a rollback digest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollbackDigest:
    """One rollback digest, with what the planners need to act on it."""

    code: str
    label: str
    active: bool
    null_ratio: float
    column: str
    checksum: str
    ratio: float
    job_id: str
    batch_size: int
    status: RollbackDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackDigestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollbackDigestStatus) -> bool:
        match self.status:
            case RollbackDigestStatus.PLANNED:
                return next_ == RollbackDigestStatus.SCHEDULED or next_ == RollbackDigestStatus.COMPLETED
            case RollbackDigestStatus.SCHEDULED:
                match next_:
                    case RollbackDigestStatus.IN_PROGRESS:
                        return True
                return False
            case RollbackDigestStatus.IN_PROGRESS:
                return next_ == RollbackDigestStatus.COMPLETED or next_ == RollbackDigestStatus.CANCELLED
            case RollbackDigestStatus.COMPLETED:
                return next_ == RollbackDigestStatus.CANCELLED
        return False

    def move_to(self, next_: RollbackDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rollback digest'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.batch_size) * self.null_ratio, 2)

    def copy(self) -> RollbackDigest:
        return RollbackDigest(
            code=self.code,
            label=self.label,
            active=self.active,
            null_ratio=self.null_ratio,
            column=self.column,
            checksum=self.checksum,
            ratio=self.ratio,
            job_id=self.job_id,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rollback_digest(code: str, label: str) -> RollbackDigest:
    """Starts a rollback digest in status planned."""
    return RollbackDigest(
        code=code,
        label=label,
        active=False,
        null_ratio=0.0,
        column="",
        checksum="",
        ratio=0.0,
        job_id="",
        batch_size=0,
        status=RollbackDigestStatus.PLANNED,
    )


class RollbackDigestRule(Protocol):
    """A rule a rollback digest must pass. Check returns its problems, or none."""

    def check(self, item: RollbackDigest) -> list[str]: ...


@dataclass
class RollbackDigestColumnLengthRule:
    max_length: int

    def check(self, item: RollbackDigest) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackDigestBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: RollbackDigest) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class RollbackDigestActiveGuardRule:
    limit: float

    def check(self, item: RollbackDigest) -> list[str]:
        if item.active and item.null_ratio > self.limit:
            return [f"null ratio {item.null_ratio} exceeds {self.limit} while active"]
        return []


@dataclass
class RollbackDigestNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: RollbackDigest) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollbackDigestCodeLengthRule:
    max_length: int

    def check(self, item: RollbackDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackDigestCodePrefixRule:
    prefix: str

    def check(self, item: RollbackDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollbackDigestValidator:
    """Runs every rule of a rollback digest."""

    rules: list[RollbackDigestRule]

    def validate(self, item: RollbackDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollbackDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_digest_validator() -> RollbackDigestValidator:
    return RollbackDigestValidator(
        rules=[RollbackDigestColumnLengthRule(max_length=1000), RollbackDigestBatchSizeRangeRule(min=255, max=3600), RollbackDigestActiveGuardRule(limit=6.2), RollbackDigestNullRatioRangeRule(min=7.5, max=1772.2), RollbackDigestCodeLengthRule(max_length=3600), RollbackDigestCodePrefixRule(prefix="REF")],
    )


class RollbackDigestStore(Protocol):
    """Keeps rollback digests by code."""

    def find(self, code: str) -> RollbackDigest | None: ...

    def save(self, item: RollbackDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackDigest]: ...


@dataclass
class MemoryRollbackDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackDigest]
    order: list[str]

    def find(self, code: str) -> RollbackDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackDigest) -> None:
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

    def list(self) -> list[RollbackDigest]:
        out: list[RollbackDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_digest_store() -> RollbackDigestStore:
    return MemoryRollbackDigestStore(items={}, order=[])


@dataclass
class CachedRollbackDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackDigestStore
    entries: dict[str, RollbackDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackDigest]:
        return self.inner.list()


def new_cached_rollback_digest_store(
    inner: MemoryRollbackDigestStore,
    ttl: int,
    clock: Clock,
) -> RollbackDigestStore:
    return CachedRollbackDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackDigestQuery:
    """Selects rollback digests. Empty fields match all."""

    label: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackDigest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackDigest]) -> list[RollbackDigest]:
        matched: list[RollbackDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_digests(store: RollbackDigestStore, query: RollbackDigestQuery) -> list[RollbackDigest]:
    return query.apply(store.list())


class RollbackDigestStep(Protocol):
    """One step of the rollback digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackDigest, value: float) -> float: ...


@dataclass
class RollbackDigestRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: RollbackDigest, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class TieredRollbackDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollbackDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapRollbackDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollbackDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelRollbackDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RollbackDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumRollbackDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollbackDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentRollbackDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollbackDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollbackDigestEngine:
    """Runs the rollback digest steps in order and keeps a trace of each."""

    steps: list[RollbackDigestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollbackDigest) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollbackDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rollback_digest_engine() -> RollbackDigestEngine:
    return RollbackDigestEngine(
        steps=[RollbackDigestRatioOffsetAdjuster(weight=1.11), TieredRollbackDigestAdjuster(bounds=[3863.0, 5127.0], rates=[1.16, 0.89]), CapRollbackDigestAdjuster(cap=26369.0), LabelRollbackDigestAdjuster(factors={"south": 0.88, "retail": 1.38, "west": 1.39}), MinimumRollbackDigestAdjuster(minimum=17.0), PercentRollbackDigestAdjuster(percent=21.8)],
        trace=[],
        floor=0.2,
        ceiling=73611.3,
    )


@dataclass
class RollbackDigestView:
    """How screens and exports show a rollback digest."""

    code: str
    label_text: str
    active: str
    null_ratio_text: str
    column_text: str
    checksum: str
    ratio_text: str
    job_id: str
    batch_size: str
    status_label: str


def to_rollback_digest_view(item: RollbackDigest) -> RollbackDigestView:
    return RollbackDigestView(
        code=truncate(item.code, 80),
        label_text=item.label,
        active=f"{item.active}",
        null_ratio_text=format(item.null_ratio, ".2f"),
        column_text=item.column,
        checksum=item.checksum,
        ratio_text=format(item.ratio, ".2f"),
        job_id=item.job_id,
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_rollback_digest_views(items: list[RollbackDigest]) -> list[RollbackDigestView]:
    views: list[RollbackDigestView] = []
    for item in items:
        views.append(to_rollback_digest_view(item))
    return views


def sum_rollback_digest_view(view: RollbackDigestView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_ratio = float(view.ratio_text)
    parsed_batch_size = int(view.batch_size)
    return parsed_null_ratio + parsed_ratio + float(parsed_batch_size)


@dataclass
class RollbackDigestManager:
    """Moves rollback digests through their life cycle and keeps a journal of what it did."""

    store: RollbackDigestStore
    validator: RollbackDigestValidator
    clock: Clock
    journal: list[str]
    engine: RollbackDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollbackDigestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollbackDigestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback digest {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_rollback_digest_manager(store: RollbackDigestStore, clock: Clock) -> RollbackDigestManager:
    return RollbackDigestManager(
        store=store,
        validator=default_rollback_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_rollback_digest_engine(),
    )


def rollback_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97328.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97328.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rollback_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_scheduled_rollback_rollups_for_digest(items: list[ScheduledRollbackRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_rollback_digests_from_rollup(items: list[ScheduledRollbackRollup]) -> list[RollbackDigest]:
    out: list[RollbackDigest] = []
    for item in items:
        derived = new_rollback_digest(item.code + "-next", item.label())
        out.append(derived)
    return out


def rank_rollback_digest(item: RollbackDigest) -> float:
    return regional_rollback_score_weight(1, True)
