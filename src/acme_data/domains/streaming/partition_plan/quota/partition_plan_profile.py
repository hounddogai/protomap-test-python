"""Partition plan profiles: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PartitionPlanProfileStatus(StrEnum):
    """Where a partition plan profile is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PartitionPlanProfile:
    """One partition plan profile, with what the planners need to act on it."""

    code: str
    title: str
    phone: str
    label: str
    created_at: int
    duration_minutes: int
    status: PartitionPlanProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanProfileStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanProfileStatus) -> bool:
        match self.status:
            case PartitionPlanProfileStatus.REQUESTED:
                return next_ == PartitionPlanProfileStatus.REVOKED or next_ == PartitionPlanProfileStatus.EXPIRED
            case PartitionPlanProfileStatus.GRANTED:
                return next_ == PartitionPlanProfileStatus.REVOKED or next_ == PartitionPlanProfileStatus.EXPIRED
            case PartitionPlanProfileStatus.REVOKED:
                return next_ == PartitionPlanProfileStatus.EXPIRED
        return False

    def move_to(self, next_: PartitionPlanProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'partition plan profile'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.duration_minutes) * float(self.created_at), 2)

    def copy(self) -> PartitionPlanProfile:
        return PartitionPlanProfile(
            code=self.code,
            title=self.title,
            phone=self.phone,
            label=self.label,
            created_at=self.created_at,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_partition_plan_profile(code: str, title: str) -> PartitionPlanProfile:
    """Starts a partition plan profile in status requested."""
    return PartitionPlanProfile(
        code=code,
        title=title,
        phone="",
        label="",
        created_at=0,
        duration_minutes=0,
        status=PartitionPlanProfileStatus.REQUESTED,
    )


class PartitionPlanProfileRule(Protocol):
    """A rule a partition plan profile must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanProfile) -> list[str]: ...


@dataclass
class PartitionPlanProfileRequiredCodeRule:
    message: str

    def check(self, item: PartitionPlanProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanProfileRequiredLabelRule:
    message: str

    def check(self, item: PartitionPlanProfile) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanProfileAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: PartitionPlanProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is out of range"]
        return []


@dataclass
class PartitionPlanProfileValidator:
    """Runs every rule of a partition plan profile."""

    rules: list[PartitionPlanProfileRule]

    def validate(self, item: PartitionPlanProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PartitionPlanProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_profile_validator() -> PartitionPlanProfileValidator:
    return PartitionPlanProfileValidator(
        rules=[PartitionPlanProfileRequiredCodeRule(message="partition plan profile needs a value"), PartitionPlanProfileRequiredLabelRule(message="partition plan profile needs a value"), PartitionPlanProfileAllowedPhoneRule(allowed=["strict"])],
    )


class PartitionPlanProfileStore(Protocol):
    """Keeps partition plan profiles by code."""

    def find(self, code: str) -> PartitionPlanProfile | None: ...

    def save(self, item: PartitionPlanProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanProfile]: ...


@dataclass
class MemoryPartitionPlanProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanProfile]
    order: list[str]

    def find(self, code: str) -> PartitionPlanProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanProfile) -> None:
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

    def list(self) -> list[PartitionPlanProfile]:
        out: list[PartitionPlanProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_profile_store() -> PartitionPlanProfileStore:
    return MemoryPartitionPlanProfileStore(items={}, order=[])


@dataclass
class CachedPartitionPlanProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanProfileStore
    entries: dict[str, PartitionPlanProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanProfile]:
        return self.inner.list()


def new_cached_partition_plan_profile_store(
    inner: MemoryPartitionPlanProfileStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanProfileStore:
    return CachedPartitionPlanProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanProfileQuery:
    """Selects partition plan profiles. Empty fields match all."""

    title: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanProfile) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanProfile]) -> list[PartitionPlanProfile]:
        matched: list[PartitionPlanProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_profiles(
    store: PartitionPlanProfileStore,
    query: PartitionPlanProfileQuery,
) -> list[PartitionPlanProfile]:
    return query.apply(store.list())


class PartitionPlanProfileAdjuster(Protocol):
    """One step of the partition plan profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanProfile, value: float) -> float: ...


@dataclass
class PartitionPlanProfileCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: PartitionPlanProfile, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class CapPartitionPlanProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PartitionPlanProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentPartitionPlanProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PartitionPlanProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PartitionPlanProfileEngine:
    """Runs the partition plan profile steps in order and keeps a trace of each."""

    steps: list[PartitionPlanProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PartitionPlanProfile) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PartitionPlanProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_partition_plan_profile_engine() -> PartitionPlanProfileEngine:
    return PartitionPlanProfileEngine(
        steps=[PartitionPlanProfileCreatedAtOffsetAdjuster(weight=0.8), CapPartitionPlanProfileAdjuster(cap=48290.0), PercentPartitionPlanProfileAdjuster(percent=-22.4)],
        trace=[],
        floor=4.5,
        ceiling=68413.0,
    )


@dataclass
class PartitionPlanProfileView:
    """How screens and exports show a partition plan profile."""

    code: str
    title_text: str
    phone_text: str
    label_text: str
    created_at: str
    duration_minutes_text: str
    status_label: str


def to_partition_plan_profile_view(item: PartitionPlanProfile) -> PartitionPlanProfileView:
    return PartitionPlanProfileView(
        code=item.code,
        title_text=truncate(item.title, 80),
        phone_text=item.phone,
        label_text=item.label,
        created_at=str(item.created_at),
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_profile_views(items: list[PartitionPlanProfile]) -> list[PartitionPlanProfileView]:
    views: list[PartitionPlanProfileView] = []
    for item in items:
        views.append(to_partition_plan_profile_view(item))
    return views


def sum_partition_plan_profile_view(view: PartitionPlanProfileView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return float(parsed_created_at) + float(parsed_duration_minutes)


@dataclass
class PartitionPlanProfileReport:
    """Totals of partition plan profiles by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_partition_plan_profile_report(
    title: str,
    items: list[PartitionPlanProfile],
    clock: Clock,
) -> PartitionPlanProfileReport:
    groups: dict[str, list[PartitionPlanProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PartitionPlanProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return PartitionPlanProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PartitionPlanProfileService:
    """Moves partition plan profiles through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanProfileStore
    validator: PartitionPlanProfileValidator
    clock: Clock
    journal: list[str]
    engine: PartitionPlanProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanProfileStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanProfileStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan profile {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_partition_plan_profile_service(
    store: PartitionPlanProfileStore,
    clock: Clock,
) -> PartitionPlanProfileService:
    return PartitionPlanProfileService(
        store=store,
        validator=default_partition_plan_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_partition_plan_profile_engine(),
    )


def partition_plan_profile_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def partition_plan_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 13983.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 13983.0:
            break
        spent += amount
        accepted += 1
    return accepted
