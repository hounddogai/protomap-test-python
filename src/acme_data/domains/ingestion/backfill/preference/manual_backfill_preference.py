"""Manual backfill preferences: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualBackfillPreferenceStatus(StrEnum):
    """Where a manual backfill preference is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualBackfillPreference:
    """A manual backfill preference. Its code is unique within a tenant."""

    code: str
    label: str
    null_ratio: float
    model_id: str
    amount: float
    grace_days: int
    expires_at: int
    floor_value: float
    summary: str
    status: ManualBackfillPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualBackfillPreferenceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualBackfillPreferenceStatus) -> bool:
        match self.status:
            case ManualBackfillPreferenceStatus.NEW:
                match next_:
                    case ManualBackfillPreferenceStatus.QUEUED | ManualBackfillPreferenceStatus.FAILED:
                        return True
                return False
            case ManualBackfillPreferenceStatus.QUEUED:
                match next_:
                    case ManualBackfillPreferenceStatus.RUNNING | ManualBackfillPreferenceStatus.FAILED:
                        return True
                return False
            case ManualBackfillPreferenceStatus.RUNNING:
                return next_ == ManualBackfillPreferenceStatus.DONE
            case ManualBackfillPreferenceStatus.DONE:
                match next_:
                    case ManualBackfillPreferenceStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualBackfillPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual backfill preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_exposure(self) -> float:
        return round(self.floor_value * float(self.expires_at), 2)

    def copy(self) -> ManualBackfillPreference:
        return ManualBackfillPreference(
            code=self.code,
            label=self.label,
            null_ratio=self.null_ratio,
            model_id=self.model_id,
            amount=self.amount,
            grace_days=self.grace_days,
            expires_at=self.expires_at,
            floor_value=self.floor_value,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_backfill_preference(code: str, label: str) -> ManualBackfillPreference:
    """Starts a manual backfill preference in status new."""
    return ManualBackfillPreference(
        code=code,
        label=label,
        null_ratio=0.0,
        model_id="",
        amount=0.0,
        grace_days=0,
        expires_at=0,
        floor_value=0.0,
        summary="",
        status=ManualBackfillPreferenceStatus.NEW,
    )


class ManualBackfillPreferenceRule(Protocol):
    """A rule a manual backfill preference must pass. Check returns its problems, or none."""

    def check(self, item: ManualBackfillPreference) -> list[str]: ...


@dataclass
class ManualBackfillPreferenceRequiredCodeRule:
    message: str

    def check(self, item: ManualBackfillPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualBackfillPreferenceAmountRangeRule:
    min: float
    max: float

    def check(self, item: ManualBackfillPreference) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class ManualBackfillPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: ManualBackfillPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualBackfillPreferenceRequiredSummaryRule:
    message: str

    def check(self, item: ManualBackfillPreference) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualBackfillPreferenceNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: ManualBackfillPreference) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualBackfillPreferenceValidator:
    """Runs every rule of a manual backfill preference."""

    rules: list[ManualBackfillPreferenceRule]

    def validate(self, item: ManualBackfillPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualBackfillPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualBackfillPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_backfill_preference_validator() -> ManualBackfillPreferenceValidator:
    return ManualBackfillPreferenceValidator(
        rules=[ManualBackfillPreferenceRequiredCodeRule(message="manual backfill preference needs this field"), ManualBackfillPreferenceAmountRangeRule(min=1.7, max=3655.9), ManualBackfillPreferenceCodePrefixRule(prefix="REF"), ManualBackfillPreferenceRequiredSummaryRule(message="manual backfill preference needs a value"), ManualBackfillPreferenceNullRatioRangeRule(min=8.0, max=2197.3)],
    )


class ManualBackfillPreferenceStore(Protocol):
    """Keeps manual backfill preferences by code."""

    def find(self, code: str) -> ManualBackfillPreference | None: ...

    def save(self, item: ManualBackfillPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualBackfillPreference]: ...


@dataclass
class MemoryManualBackfillPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualBackfillPreference]
    order: list[str]

    def find(self, code: str) -> ManualBackfillPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualBackfillPreference) -> None:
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

    def list(self) -> list[ManualBackfillPreference]:
        out: list[ManualBackfillPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_backfill_preference_store() -> ManualBackfillPreferenceStore:
    return MemoryManualBackfillPreferenceStore(items={}, order=[])


@dataclass
class CachedManualBackfillPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualBackfillPreferenceStore
    entries: dict[str, ManualBackfillPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualBackfillPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualBackfillPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualBackfillPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualBackfillPreference]:
        return self.inner.list()


def new_cached_manual_backfill_preference_store(
    inner: MemoryManualBackfillPreferenceStore,
    ttl: int,
    clock: Clock,
) -> ManualBackfillPreferenceStore:
    return CachedManualBackfillPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualBackfillPreferenceQuery:
    """Selects manual backfill preferences. Empty fields match all."""

    label: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualBackfillPreference) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualBackfillPreference]) -> list[ManualBackfillPreference]:
        matched: list[ManualBackfillPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_backfill_preferences(
    store: ManualBackfillPreferenceStore,
    query: ManualBackfillPreferenceQuery,
) -> list[ManualBackfillPreference]:
    return query.apply(store.list())


class ManualBackfillPreferenceFactor(Protocol):
    """One step of the manual backfill preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualBackfillPreference, value: float) -> float: ...


@dataclass
class FlaggedManualBackfillPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualBackfillPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapManualBackfillPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualBackfillPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelManualBackfillPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ManualBackfillPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualBackfillPreferenceFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: ManualBackfillPreference, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class PercentManualBackfillPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualBackfillPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualBackfillPreferenceEngine:
    """Runs the manual backfill preference steps in order and keeps a trace of each."""

    steps: list[ManualBackfillPreferenceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualBackfillPreference) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[ManualBackfillPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_backfill_preference_engine(flags: Registry) -> ManualBackfillPreferenceEngine:
    return ManualBackfillPreferenceEngine(
        steps=[FlaggedManualBackfillPreferenceAdjuster(flags=flags, flag="manual-backfill-preference-pending", percent=-1.6), CapManualBackfillPreferenceAdjuster(cap=24312.0), LabelManualBackfillPreferenceAdjuster(factors={"west": 1.24}), ManualBackfillPreferenceFloorValueOffsetAdjuster(weight=0.54), PercentManualBackfillPreferenceAdjuster(percent=-6.5)],
        trace=[],
        floor=3.4,
        ceiling=71596.9,
    )


def manual_backfill_preference_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_manual_backfill_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-backfill-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def manual_backfill_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48303.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48303.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_backfill_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
