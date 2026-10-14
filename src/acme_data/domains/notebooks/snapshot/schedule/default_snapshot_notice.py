"""Default snapshot notices: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.snapshot.schedule_estimate import ScheduleEstimate
from acme_data.domains.notebooks.schedule.snapshot.scheduled_schedule_snapshot import (
    normalize_scheduled_schedule_snapshot_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultSnapshotNoticeStatus(StrEnum):
    """Where a default snapshot notice is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultSnapshotNotice:
    """A default snapshot notice. Its code is unique within a tenant."""

    code: str
    title: str
    version: int
    created_at: int
    job_id: str
    revision: int
    duration_minutes: int
    column: str
    channel: str
    status: DefaultSnapshotNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultSnapshotNoticeStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultSnapshotNoticeStatus) -> bool:
        match self.status:
            case DefaultSnapshotNoticeStatus.OPEN:
                match next_:
                    case DefaultSnapshotNoticeStatus.ARCHIVED:
                        return True
                return False
            case DefaultSnapshotNoticeStatus.IN_REVIEW:
                match next_:
                    case DefaultSnapshotNoticeStatus.RESOLVED | DefaultSnapshotNoticeStatus.ARCHIVED:
                        return True
                return False
            case DefaultSnapshotNoticeStatus.RESOLVED:
                return next_ == DefaultSnapshotNoticeStatus.ARCHIVED
            case DefaultSnapshotNoticeStatus.REOPENED:
                return next_ == DefaultSnapshotNoticeStatus.ARCHIVED
        return False

    def move_to(self, next_: DefaultSnapshotNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default snapshot notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_value(self) -> float:
        return round(float(self.version) - float(self.created_at), 2)

    def copy(self) -> DefaultSnapshotNotice:
        return DefaultSnapshotNotice(
            code=self.code,
            title=self.title,
            version=self.version,
            created_at=self.created_at,
            job_id=self.job_id,
            revision=self.revision,
            duration_minutes=self.duration_minutes,
            column=self.column,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_default_snapshot_notice(code: str, title: str) -> DefaultSnapshotNotice:
    """Starts a default snapshot notice in status open."""
    return DefaultSnapshotNotice(
        code=code,
        title=title,
        version=0,
        created_at=0,
        job_id="",
        revision=0,
        duration_minutes=0,
        column="",
        channel="",
        status=DefaultSnapshotNoticeStatus.OPEN,
    )


class DefaultSnapshotNoticeRule(Protocol):
    """A rule a default snapshot notice must pass. Check returns its problems, or none."""

    def check(self, item: DefaultSnapshotNotice) -> list[str]: ...


@dataclass
class DefaultSnapshotNoticeRequiredJobIdRule:
    message: str

    def check(self, item: DefaultSnapshotNotice) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultSnapshotNoticeDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: DefaultSnapshotNotice) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class DefaultSnapshotNoticeColumnLengthRule:
    max_length: int

    def check(self, item: DefaultSnapshotNotice) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultSnapshotNoticeCodePrefixRule:
    prefix: str

    def check(self, item: DefaultSnapshotNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultSnapshotNoticeValidator:
    """Runs every rule of a default snapshot notice."""

    rules: list[DefaultSnapshotNoticeRule]

    def validate(self, item: DefaultSnapshotNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultSnapshotNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultSnapshotNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_snapshot_notice_validator() -> DefaultSnapshotNoticeValidator:
    return DefaultSnapshotNoticeValidator(
        rules=[DefaultSnapshotNoticeRequiredJobIdRule(message="default snapshot notice needs a value"), DefaultSnapshotNoticeDurationMinutesRangeRule(min=3600, max=86400), DefaultSnapshotNoticeColumnLengthRule(max_length=80), DefaultSnapshotNoticeCodePrefixRule(prefix="X")],
    )


class DefaultSnapshotNoticeStore(Protocol):
    """Keeps default snapshot notices by code."""

    def find(self, code: str) -> DefaultSnapshotNotice | None: ...

    def save(self, item: DefaultSnapshotNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultSnapshotNotice]: ...


@dataclass
class MemoryDefaultSnapshotNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultSnapshotNotice]
    order: list[str]

    def find(self, code: str) -> DefaultSnapshotNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultSnapshotNotice) -> None:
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

    def list(self) -> list[DefaultSnapshotNotice]:
        out: list[DefaultSnapshotNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_snapshot_notice_store() -> DefaultSnapshotNoticeStore:
    return MemoryDefaultSnapshotNoticeStore(items={}, order=[])


@dataclass
class CachedDefaultSnapshotNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultSnapshotNoticeStore
    entries: dict[str, DefaultSnapshotNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultSnapshotNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultSnapshotNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultSnapshotNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultSnapshotNotice]:
        return self.inner.list()


def new_cached_default_snapshot_notice_store(
    inner: MemoryDefaultSnapshotNoticeStore,
    ttl: int,
    clock: Clock,
) -> DefaultSnapshotNoticeStore:
    return CachedDefaultSnapshotNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultSnapshotNoticeQuery:
    """Selects default snapshot notices. Empty fields match all."""

    channel: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultSnapshotNotice) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultSnapshotNotice]) -> list[DefaultSnapshotNotice]:
        matched: list[DefaultSnapshotNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_snapshot_notices(
    store: DefaultSnapshotNoticeStore,
    query: DefaultSnapshotNoticeQuery,
) -> list[DefaultSnapshotNotice]:
    return query.apply(store.list())


class DefaultSnapshotNoticeStep(Protocol):
    """One step of the default snapshot notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultSnapshotNotice, value: float) -> float: ...


@dataclass
class FlaggedDefaultSnapshotNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultSnapshotNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDefaultSnapshotNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultSnapshotNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultSnapshotNoticeCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: DefaultSnapshotNotice, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class DefaultSnapshotNoticeEngine:
    """Runs the default snapshot notice steps in order and keeps a trace of each."""

    steps: list[DefaultSnapshotNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultSnapshotNotice) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[DefaultSnapshotNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_snapshot_notice_engine(flags: Registry) -> DefaultSnapshotNoticeEngine:
    return DefaultSnapshotNoticeEngine(
        steps=[FlaggedDefaultSnapshotNoticeAdjuster(flags=flags, flag="default-snapshot-notice-tiered", percent=8.6), CapDefaultSnapshotNoticeAdjuster(cap=25892.0), DefaultSnapshotNoticeCreatedAtOffsetAdjuster(weight=1.07)],
        trace=[],
        floor=1.7,
        ceiling=68566.4,
    )


@dataclass
class DefaultSnapshotNoticeDesk:
    """Moves default snapshot notices through their life cycle and keeps a journal of what it did."""

    store: DefaultSnapshotNoticeStore
    validator: DefaultSnapshotNoticeValidator
    clock: Clock
    journal: list[str]
    engine: DefaultSnapshotNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default snapshot notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultSnapshotNoticeStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default snapshot notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultSnapshotNoticeStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default snapshot notice {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_snapshot_notice_desk(
    store: DefaultSnapshotNoticeStore,
    clock: Clock,
    flags: Registry,
) -> DefaultSnapshotNoticeDesk:
    return DefaultSnapshotNoticeDesk(
        store=store,
        validator=default_default_snapshot_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_default_snapshot_notice_engine(flags),
    )


def default_snapshot_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91466.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91466.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_default_snapshot_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-snapshot-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def default_snapshot_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.3
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_default_snapshot_notice_code(code: str) -> str:
    """Puts a default snapshot notice code in its canonical DSN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DSN-"):
        return clean
    return f"DSN-{clean.replace(' ', '-')}"


def summarize_schedule_estimates_for_notice(items: list[ScheduleEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_default_snapshot_notices_from_estimate(items: list[ScheduleEstimate]) -> list[DefaultSnapshotNotice]:
    out: list[DefaultSnapshotNotice] = []
    for item in items:
        derived = new_default_snapshot_notice(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_default_snapshot_notice(item: DefaultSnapshotNotice) -> str:
    return normalize_scheduled_schedule_snapshot_code(item.code)
