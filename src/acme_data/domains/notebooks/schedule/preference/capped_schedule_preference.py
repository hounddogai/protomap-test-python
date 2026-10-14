"""Capped schedule preferences: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedSchedulePreferenceStatus(StrEnum):
    """Where a capped schedule preference is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedSchedulePreference:
    """A capped schedule preference. Its code is unique within a tenant."""

    code: str
    title: str
    limit: int
    priority: int
    channel: str
    archived: bool
    label: str
    status: CappedSchedulePreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedSchedulePreferenceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedSchedulePreferenceStatus) -> bool:
        match self.status:
            case CappedSchedulePreferenceStatus.PROPOSED:
                match next_:
                    case CappedSchedulePreferenceStatus.APPROVED | CappedSchedulePreferenceStatus.WITHDRAWN:
                        return True
                return False
            case CappedSchedulePreferenceStatus.APPROVED:
                return next_ == CappedSchedulePreferenceStatus.REJECTED or next_ == CappedSchedulePreferenceStatus.WITHDRAWN
            case CappedSchedulePreferenceStatus.REJECTED:
                match next_:
                    case CappedSchedulePreferenceStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CappedSchedulePreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped schedule preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'capped schedule preference'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.priority) - float(self.limit), 2)

    def copy(self) -> CappedSchedulePreference:
        return CappedSchedulePreference(
            code=self.code,
            title=self.title,
            limit=self.limit,
            priority=self.priority,
            channel=self.channel,
            archived=self.archived,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_capped_schedule_preference(code: str, title: str) -> CappedSchedulePreference:
    """Starts a capped schedule preference in status proposed."""
    return CappedSchedulePreference(
        code=code,
        title=title,
        limit=0,
        priority=0,
        channel="",
        archived=False,
        label="",
        status=CappedSchedulePreferenceStatus.PROPOSED,
    )


class CappedSchedulePreferenceRule(Protocol):
    """A rule a capped schedule preference must pass. Check returns its problems, or none."""

    def check(self, item: CappedSchedulePreference) -> list[str]: ...


@dataclass
class CappedSchedulePreferenceLimitRangeRule:
    min: int
    max: int

    def check(self, item: CappedSchedulePreference) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class CappedSchedulePreferenceRequiredCodeRule:
    message: str

    def check(self, item: CappedSchedulePreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedSchedulePreferenceRequiredLabelRule:
    message: str

    def check(self, item: CappedSchedulePreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedSchedulePreferenceArchivedGuardRule:
    limit: int

    def check(self, item: CappedSchedulePreference) -> list[str]:
        if item.archived and item.limit > self.limit:
            return [f"limit {item.limit} exceeds {self.limit} while archived"]
        return []


@dataclass
class CappedSchedulePreferenceValidator:
    """Runs every rule of a capped schedule preference."""

    rules: list[CappedSchedulePreferenceRule]

    def validate(self, item: CappedSchedulePreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedSchedulePreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedSchedulePreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_schedule_preference_validator() -> CappedSchedulePreferenceValidator:
    return CappedSchedulePreferenceValidator(
        rules=[CappedSchedulePreferenceLimitRangeRule(min=16, max=80), CappedSchedulePreferenceRequiredCodeRule(message="capped schedule preference needs an entry"), CappedSchedulePreferenceRequiredLabelRule(message="capped schedule preference needs this field"), CappedSchedulePreferenceArchivedGuardRule(limit=86400)],
    )


class CappedSchedulePreferenceStore(Protocol):
    """Keeps capped schedule preferences by code."""

    def find(self, code: str) -> CappedSchedulePreference | None: ...

    def save(self, item: CappedSchedulePreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedSchedulePreference]: ...


@dataclass
class MemoryCappedSchedulePreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedSchedulePreference]
    order: list[str]

    def find(self, code: str) -> CappedSchedulePreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedSchedulePreference) -> None:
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

    def list(self) -> list[CappedSchedulePreference]:
        out: list[CappedSchedulePreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_schedule_preference_store() -> CappedSchedulePreferenceStore:
    return MemoryCappedSchedulePreferenceStore(items={}, order=[])


@dataclass
class CachedCappedSchedulePreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedSchedulePreferenceStore
    entries: dict[str, CappedSchedulePreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedSchedulePreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedSchedulePreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedSchedulePreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedSchedulePreference]:
        return self.inner.list()


def new_cached_capped_schedule_preference_store(
    inner: MemoryCappedSchedulePreferenceStore,
    ttl: int,
    clock: Clock,
) -> CappedSchedulePreferenceStore:
    return CachedCappedSchedulePreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedSchedulePreferenceQuery:
    """Selects capped schedule preferences. Empty fields match all."""

    channel: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedSchedulePreference) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedSchedulePreference]) -> list[CappedSchedulePreference]:
        matched: list[CappedSchedulePreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_schedule_preferences(
    store: CappedSchedulePreferenceStore,
    query: CappedSchedulePreferenceQuery,
) -> list[CappedSchedulePreference]:
    return query.apply(store.list())


class CappedSchedulePreferenceStep(Protocol):
    """One step of the capped schedule preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedSchedulePreference, value: float) -> float: ...


@dataclass
class PercentCappedSchedulePreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedSchedulePreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedSchedulePreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedSchedulePreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ChannelCappedSchedulePreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: CappedSchedulePreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedSchedulePreferenceEngine:
    """Runs the capped schedule preference steps in order and keeps a trace of each."""

    steps: list[CappedSchedulePreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedSchedulePreference) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[CappedSchedulePreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_schedule_preference_engine() -> CappedSchedulePreferenceEngine:
    return CappedSchedulePreferenceEngine(
        steps=[PercentCappedSchedulePreferenceAdjuster(percent=7.8), MinimumCappedSchedulePreferenceAdjuster(minimum=14.6), ChannelCappedSchedulePreferenceAdjuster(factors={"east": 0.97, "west": 0.75})],
        trace=[],
        floor=4.7,
        ceiling=51770.3,
    )


@dataclass
class CappedSchedulePreferenceReport:
    """Totals of capped schedule preferences by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_capped_schedule_preference_report(
    title: str,
    items: list[CappedSchedulePreference],
    clock: Clock,
) -> CappedSchedulePreferenceReport:
    groups: dict[str, list[CappedSchedulePreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedSchedulePreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return CappedSchedulePreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_schedule_preference_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def capped_schedule_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75245.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75245.0:
            break
        spent += amount
        accepted += 1
    return accepted
