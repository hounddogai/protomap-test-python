"""Weighted retention profiles: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedRetentionProfileStatus(StrEnum):
    """Where a weighted retention profile is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedRetentionProfile:
    """A weighted retention profile as the retention team keeps it."""

    code: str
    name: str
    budget: float
    updated_at: int
    job_id: str
    phone: str
    archived: bool
    row_count: int
    active: bool
    priority: int
    status: WeightedRetentionProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedRetentionProfileStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedRetentionProfileStatus) -> bool:
        match self.status:
            case WeightedRetentionProfileStatus.NEW:
                return next_ == WeightedRetentionProfileStatus.RUNNING or next_ == WeightedRetentionProfileStatus.DONE
            case WeightedRetentionProfileStatus.QUEUED:
                return next_ == WeightedRetentionProfileStatus.FAILED
            case WeightedRetentionProfileStatus.RUNNING:
                return next_ == WeightedRetentionProfileStatus.DONE or next_ == WeightedRetentionProfileStatus.FAILED
            case WeightedRetentionProfileStatus.DONE:
                match next_:
                    case WeightedRetentionProfileStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedRetentionProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted retention profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_total(self) -> float:
        return round(float(self.updated_at) - float(self.row_count), 2)

    def copy(self) -> WeightedRetentionProfile:
        return WeightedRetentionProfile(
            code=self.code,
            name=self.name,
            budget=self.budget,
            updated_at=self.updated_at,
            job_id=self.job_id,
            phone=self.phone,
            archived=self.archived,
            row_count=self.row_count,
            active=self.active,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_retention_profile(code: str, name: str) -> WeightedRetentionProfile:
    """Starts a weighted retention profile in status new."""
    return WeightedRetentionProfile(
        code=code,
        name=name,
        budget=0.0,
        updated_at=0,
        job_id="",
        phone="",
        archived=False,
        row_count=0,
        active=False,
        priority=0,
        status=WeightedRetentionProfileStatus.NEW,
    )


class WeightedRetentionProfileRule(Protocol):
    """A rule a weighted retention profile must pass. Check returns its problems, or none."""

    def check(self, item: WeightedRetentionProfile) -> list[str]: ...


@dataclass
class WeightedRetentionProfileArchivedGuardRule:
    limit: float

    def check(self, item: WeightedRetentionProfile) -> list[str]:
        if item.archived and item.budget > self.limit:
            return [f"budget {item.budget} exceeds {self.limit} while archived"]
        return []


@dataclass
class WeightedRetentionProfileBudgetRangeRule:
    min: float
    max: float

    def check(self, item: WeightedRetentionProfile) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedRetentionProfileUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedRetentionProfile) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedRetentionProfileAllowedCodeRule:
    allowed: list[str]

    def check(self, item: WeightedRetentionProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class WeightedRetentionProfilePriorityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedRetentionProfile) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class WeightedRetentionProfileValidator:
    """Runs every rule of a weighted retention profile."""

    rules: list[WeightedRetentionProfileRule]

    def validate(self, item: WeightedRetentionProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedRetentionProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedRetentionProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_retention_profile_validator() -> WeightedRetentionProfileValidator:
    return WeightedRetentionProfileValidator(
        rules=[WeightedRetentionProfileArchivedGuardRule(limit=5.8), WeightedRetentionProfileBudgetRangeRule(min=7.1, max=1387.1), WeightedRetentionProfileUpdatedAtRangeRule(min=64, max=80), WeightedRetentionProfileAllowedCodeRule(allowed=[]), WeightedRetentionProfilePriorityRangeRule(min=255, max=86400)],
    )


class WeightedRetentionProfileStore(Protocol):
    """Keeps weighted retention profiles by code."""

    def find(self, code: str) -> WeightedRetentionProfile | None: ...

    def save(self, item: WeightedRetentionProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedRetentionProfile]: ...


@dataclass
class MemoryWeightedRetentionProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedRetentionProfile]
    order: list[str]

    def find(self, code: str) -> WeightedRetentionProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedRetentionProfile) -> None:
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

    def list(self) -> list[WeightedRetentionProfile]:
        out: list[WeightedRetentionProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_retention_profile_store() -> WeightedRetentionProfileStore:
    return MemoryWeightedRetentionProfileStore(items={}, order=[])


@dataclass
class CachedWeightedRetentionProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedRetentionProfileStore
    entries: dict[str, WeightedRetentionProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedRetentionProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedRetentionProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedRetentionProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedRetentionProfile]:
        return self.inner.list()


def new_cached_weighted_retention_profile_store(
    inner: MemoryWeightedRetentionProfileStore,
    ttl: int,
    clock: Clock,
) -> WeightedRetentionProfileStore:
    return CachedWeightedRetentionProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedRetentionProfileQuery:
    """Selects weighted retention profiles. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedRetentionProfile) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedRetentionProfile]) -> list[WeightedRetentionProfile]:
        matched: list[WeightedRetentionProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_retention_profiles(
    store: WeightedRetentionProfileStore,
    query: WeightedRetentionProfileQuery,
) -> list[WeightedRetentionProfile]:
    return query.apply(store.list())


class WeightedRetentionProfileFactor(Protocol):
    """One step of the weighted retention profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedRetentionProfile, value: float) -> float: ...


@dataclass
class WeightedRetentionProfileUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: WeightedRetentionProfile, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class RoundingWeightedRetentionProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedRetentionProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumWeightedRetentionProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedRetentionProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedRetentionProfileEngine:
    """Runs the weighted retention profile steps in order and keeps a trace of each."""

    steps: list[WeightedRetentionProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedRetentionProfile) -> float:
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

    def evaluate_all(self, items: list[WeightedRetentionProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_retention_profile_engine() -> WeightedRetentionProfileEngine:
    return WeightedRetentionProfileEngine(
        steps=[WeightedRetentionProfileUpdatedAtOffsetAdjuster(weight=1.66), RoundingWeightedRetentionProfileAdjuster(step=5.0), MinimumWeightedRetentionProfileAdjuster(minimum=26.3)],
        trace=[],
        floor=2.5,
        ceiling=44602.6,
    )


@dataclass
class WeightedRetentionProfileReport:
    """Totals of weighted retention profiles by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_weighted_retention_profile_report(
    title: str,
    items: list[WeightedRetentionProfile],
    clock: Clock,
) -> WeightedRetentionProfileReport:
    groups: dict[str, list[WeightedRetentionProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedRetentionProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return WeightedRetentionProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedRetentionProfileDesk:
    """Moves weighted retention profiles through their life cycle and keeps a journal of what it did."""

    store: WeightedRetentionProfileStore
    validator: WeightedRetentionProfileValidator
    clock: Clock
    journal: list[str]
    engine: WeightedRetentionProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted retention profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedRetentionProfileStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted retention profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedRetentionProfileStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted retention profile {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_retention_profile_desk(
    store: WeightedRetentionProfileStore,
    clock: Clock,
) -> WeightedRetentionProfileDesk:
    return WeightedRetentionProfileDesk(
        store=store,
        validator=default_weighted_retention_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_retention_profile_engine(),
    )


def weighted_retention_profile_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_weighted_retention_profile(score: float) -> str:
    """Names the band a weighted retention profile score falls in."""
    if score < 4.7:
        return "low"
    if score < 18.9:
        return "high"
    if score < 96.6:
        return "watch"
    return "medium"


def weighted_retention_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96254.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96254.0:
            break
        spent += amount
        accepted += 1
    return accepted
