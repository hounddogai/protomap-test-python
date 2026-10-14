"""Default training run groups: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultTrainingRunGroupStatus(StrEnum):
    """Where a default training run group is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultTrainingRunGroup:
    """One default training run group, with what the planners need to act on it."""

    code: str
    name: str
    timezone: str
    contact_email: str
    score: float
    unit: str
    minimum: float
    discount: float
    dataset_id: str
    batch_size: int
    status: DefaultTrainingRunGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultTrainingRunGroupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultTrainingRunGroupStatus) -> bool:
        match self.status:
            case DefaultTrainingRunGroupStatus.IDLE:
                return next_ == DefaultTrainingRunGroupStatus.DRAINING
            case DefaultTrainingRunGroupStatus.WARMING:
                return next_ == DefaultTrainingRunGroupStatus.STOPPED
            case DefaultTrainingRunGroupStatus.READY:
                match next_:
                    case DefaultTrainingRunGroupStatus.STOPPED:
                        return True
                return False
            case DefaultTrainingRunGroupStatus.DRAINING:
                match next_:
                    case DefaultTrainingRunGroupStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultTrainingRunGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default training run group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_value(self) -> float:
        return round(self.discount * self.score, 2)

    def copy(self) -> DefaultTrainingRunGroup:
        return DefaultTrainingRunGroup(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            contact_email=self.contact_email,
            score=self.score,
            unit=self.unit,
            minimum=self.minimum,
            discount=self.discount,
            dataset_id=self.dataset_id,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_default_training_run_group(code: str, name: str) -> DefaultTrainingRunGroup:
    """Starts a default training run group in status idle."""
    return DefaultTrainingRunGroup(
        code=code,
        name=name,
        timezone="",
        contact_email="",
        score=0.0,
        unit="",
        minimum=0.0,
        discount=0.0,
        dataset_id="",
        batch_size=0,
        status=DefaultTrainingRunGroupStatus.IDLE,
    )


class DefaultTrainingRunGroupRule(Protocol):
    """A rule a default training run group must pass. Check returns its problems, or none."""

    def check(self, item: DefaultTrainingRunGroup) -> list[str]: ...


@dataclass
class DefaultTrainingRunGroupCodePrefixRule:
    prefix: str

    def check(self, item: DefaultTrainingRunGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultTrainingRunGroupRequiredContactEmailRule:
    message: str

    def check(self, item: DefaultTrainingRunGroup) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultTrainingRunGroupNameLengthRule:
    max_length: int

    def check(self, item: DefaultTrainingRunGroup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultTrainingRunGroupValidator:
    """Runs every rule of a default training run group."""

    rules: list[DefaultTrainingRunGroupRule]

    def validate(self, item: DefaultTrainingRunGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultTrainingRunGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultTrainingRunGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_training_run_group_validator() -> DefaultTrainingRunGroupValidator:
    return DefaultTrainingRunGroupValidator(
        rules=[DefaultTrainingRunGroupCodePrefixRule(prefix="Q"), DefaultTrainingRunGroupRequiredContactEmailRule(message="default training run group needs a value"), DefaultTrainingRunGroupNameLengthRule(max_length=16)],
    )


class DefaultTrainingRunGroupStore(Protocol):
    """Keeps default training run groups by code."""

    def find(self, code: str) -> DefaultTrainingRunGroup | None: ...

    def save(self, item: DefaultTrainingRunGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultTrainingRunGroup]: ...


@dataclass
class MemoryDefaultTrainingRunGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultTrainingRunGroup]
    order: list[str]

    def find(self, code: str) -> DefaultTrainingRunGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultTrainingRunGroup) -> None:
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

    def list(self) -> list[DefaultTrainingRunGroup]:
        out: list[DefaultTrainingRunGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_training_run_group_store() -> DefaultTrainingRunGroupStore:
    return MemoryDefaultTrainingRunGroupStore(items={}, order=[])


@dataclass
class CachedDefaultTrainingRunGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultTrainingRunGroupStore
    entries: dict[str, DefaultTrainingRunGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultTrainingRunGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultTrainingRunGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultTrainingRunGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultTrainingRunGroup]:
        return self.inner.list()


def new_cached_default_training_run_group_store(
    inner: MemoryDefaultTrainingRunGroupStore,
    ttl: int,
    clock: Clock,
) -> DefaultTrainingRunGroupStore:
    return CachedDefaultTrainingRunGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultTrainingRunGroupQuery:
    """Selects default training run groups. Empty fields match all."""

    unit: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultTrainingRunGroup) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultTrainingRunGroup]) -> list[DefaultTrainingRunGroup]:
        matched: list[DefaultTrainingRunGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_training_run_groups(
    store: DefaultTrainingRunGroupStore,
    query: DefaultTrainingRunGroupQuery,
) -> list[DefaultTrainingRunGroup]:
    return query.apply(store.list())


@dataclass
class DefaultTrainingRunGroupReport:
    """Totals of default training run groups by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_default_training_run_group_report(
    title: str,
    items: list[DefaultTrainingRunGroup],
    clock: Clock,
) -> DefaultTrainingRunGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return DefaultTrainingRunGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_training_run_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_default_training_run_group(score: float) -> str:
    """Names the band a default training run group score falls in."""
    if score < 9.8:
        return "elevated"
    if score < 16.3:
        return "high"
    if score < 80.3:
        return "watch"
    return "ok"
