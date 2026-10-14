"""Rolling quarantine groups: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class RollingQuarantineGroupStatus(StrEnum):
    """Where a rolling quarantine group is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingQuarantineGroup:
    """A rolling quarantine group as the quarantine team keeps it."""

    code: str
    label: str
    title: str
    budget: float
    owner_team: str
    contact_email: str
    attempts: int
    bytes_scanned: int
    revision: int
    status: RollingQuarantineGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingQuarantineGroupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingQuarantineGroupStatus) -> bool:
        match self.status:
            case RollingQuarantineGroupStatus.PLANNED:
                return next_ == RollingQuarantineGroupStatus.IN_PROGRESS
            case RollingQuarantineGroupStatus.SCHEDULED:
                match next_:
                    case RollingQuarantineGroupStatus.COMPLETED | RollingQuarantineGroupStatus.CANCELLED:
                        return True
                return False
            case RollingQuarantineGroupStatus.IN_PROGRESS:
                match next_:
                    case RollingQuarantineGroupStatus.CANCELLED:
                        return True
                return False
            case RollingQuarantineGroupStatus.COMPLETED:
                match next_:
                    case RollingQuarantineGroupStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingQuarantineGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling quarantine group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_total(self) -> float:
        return round(self.budget - float(self.attempts), 2)

    def copy(self) -> RollingQuarantineGroup:
        return RollingQuarantineGroup(
            code=self.code,
            label=self.label,
            title=self.title,
            budget=self.budget,
            owner_team=self.owner_team,
            contact_email=self.contact_email,
            attempts=self.attempts,
            bytes_scanned=self.bytes_scanned,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_rolling_quarantine_group(code: str, label: str) -> RollingQuarantineGroup:
    """Starts a rolling quarantine group in status planned."""
    return RollingQuarantineGroup(
        code=code,
        label=label,
        title="",
        budget=0.0,
        owner_team="",
        contact_email="",
        attempts=0,
        bytes_scanned=0,
        revision=0,
        status=RollingQuarantineGroupStatus.PLANNED,
    )


class RollingQuarantineGroupRule(Protocol):
    """A rule a rolling quarantine group must pass. Check returns its problems, or none."""

    def check(self, item: RollingQuarantineGroup) -> list[str]: ...


@dataclass
class RollingQuarantineGroupOwnerTeamLengthRule:
    max_length: int

    def check(self, item: RollingQuarantineGroup) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingQuarantineGroupBudgetRangeRule:
    min: float
    max: float

    def check(self, item: RollingQuarantineGroup) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingQuarantineGroupAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: RollingQuarantineGroup) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingQuarantineGroupBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: RollingQuarantineGroup) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingQuarantineGroupRequiredTitleRule:
    message: str

    def check(self, item: RollingQuarantineGroup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingQuarantineGroupRequiredLabelRule:
    message: str

    def check(self, item: RollingQuarantineGroup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingQuarantineGroupValidator:
    """Runs every rule of a rolling quarantine group."""

    rules: list[RollingQuarantineGroupRule]

    def validate(self, item: RollingQuarantineGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingQuarantineGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingQuarantineGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_quarantine_group_validator() -> RollingQuarantineGroupValidator:
    return RollingQuarantineGroupValidator(
        rules=[RollingQuarantineGroupOwnerTeamLengthRule(max_length=32), RollingQuarantineGroupBudgetRangeRule(min=5.7, max=2732.6), RollingQuarantineGroupAttemptsRangeRule(min=80, max=1000), RollingQuarantineGroupBytesScannedRangeRule(min=64, max=80), RollingQuarantineGroupRequiredTitleRule(message="rolling quarantine group needs an entry"), RollingQuarantineGroupRequiredLabelRule(message="rolling quarantine group needs a value")],
    )


class RollingQuarantineGroupStore(Protocol):
    """Keeps rolling quarantine groups by code."""

    def find(self, code: str) -> RollingQuarantineGroup | None: ...

    def save(self, item: RollingQuarantineGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingQuarantineGroup]: ...


@dataclass
class MemoryRollingQuarantineGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingQuarantineGroup]
    order: list[str]

    def find(self, code: str) -> RollingQuarantineGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingQuarantineGroup) -> None:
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

    def list(self) -> list[RollingQuarantineGroup]:
        out: list[RollingQuarantineGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_quarantine_group_store() -> RollingQuarantineGroupStore:
    return MemoryRollingQuarantineGroupStore(items={}, order=[])


@dataclass
class CachedRollingQuarantineGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingQuarantineGroupStore
    entries: dict[str, RollingQuarantineGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingQuarantineGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingQuarantineGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingQuarantineGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingQuarantineGroup]:
        return self.inner.list()


def new_cached_rolling_quarantine_group_store(
    inner: MemoryRollingQuarantineGroupStore,
    ttl: int,
    clock: Clock,
) -> RollingQuarantineGroupStore:
    return CachedRollingQuarantineGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingQuarantineGroupQuery:
    """Selects rolling quarantine groups. Empty fields match all."""

    owner_team: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingQuarantineGroup) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingQuarantineGroup]) -> list[RollingQuarantineGroup]:
        matched: list[RollingQuarantineGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_quarantine_groups(
    store: RollingQuarantineGroupStore,
    query: RollingQuarantineGroupQuery,
) -> list[RollingQuarantineGroup]:
    return query.apply(store.list())


class RollingQuarantineGroupModifier(Protocol):
    """One step of the rolling quarantine group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingQuarantineGroup, value: float) -> float: ...


@dataclass
class OwnerTeamRollingQuarantineGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: RollingQuarantineGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRollingQuarantineGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingQuarantineGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingQuarantineGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingQuarantineGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingQuarantineGroupEngine:
    """Runs the rolling quarantine group steps in order and keeps a trace of each."""

    steps: list[RollingQuarantineGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingQuarantineGroup) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[RollingQuarantineGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_quarantine_group_engine(flags: Registry) -> RollingQuarantineGroupEngine:
    return RollingQuarantineGroupEngine(
        steps=[OwnerTeamRollingQuarantineGroupAdjuster(factors={"east": 0.7, "north": 1.19, "central": 0.72}), FlaggedRollingQuarantineGroupAdjuster(flags=flags, flag="rolling-quarantine-group-global", percent=3.6), RoundingRollingQuarantineGroupAdjuster(step=0.5)],
        trace=[],
        floor=2.1,
        ceiling=73884.0,
    )


@dataclass
class RollingQuarantineGroupView:
    """How screens and exports show a rolling quarantine group."""

    code_text: str
    label_text: str
    title: str
    budget: str
    owner_team: str
    contact_email_text: str
    attempts: str
    bytes_scanned_text: str
    revision: str
    status_label: str


def to_rolling_quarantine_group_view(item: RollingQuarantineGroup) -> RollingQuarantineGroupView:
    return RollingQuarantineGroupView(
        code_text=item.code,
        label_text=item.label,
        title=item.title,
        budget=format(item.budget, ".2f"),
        owner_team=truncate(item.owner_team, 80),
        contact_email_text=item.contact_email,
        attempts=str(item.attempts),
        bytes_scanned_text=str(item.bytes_scanned),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_quarantine_group_views(items: list[RollingQuarantineGroup]) -> list[RollingQuarantineGroupView]:
    views: list[RollingQuarantineGroupView] = []
    for item in items:
        views.append(to_rolling_quarantine_group_view(item))
    return views


def sum_rolling_quarantine_group_view(view: RollingQuarantineGroupView) -> float:
    parsed_budget = float(view.budget)
    parsed_attempts = int(view.attempts)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return parsed_budget + float(parsed_attempts) + float(parsed_bytes_scanned)


def rolling_quarantine_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71451.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71451.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_quarantine_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
