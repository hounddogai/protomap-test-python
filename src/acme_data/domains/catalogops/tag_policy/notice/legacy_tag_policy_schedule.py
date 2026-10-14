"""Legacy tag policy schedules: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class LegacyTagPolicyScheduleStatus(StrEnum):
    """Where a legacy tag policy schedule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyTagPolicySchedule:
    """One legacy tag policy schedule, with what the planners need to act on it."""

    code: str
    name: str
    margin: float
    partition: str
    phone: str
    watermark: int
    created_at: int
    unit: str
    timezone: str
    quantity: int
    owner_team: str
    status: LegacyTagPolicyScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyTagPolicyScheduleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyTagPolicyScheduleStatus) -> bool:
        match self.status:
            case LegacyTagPolicyScheduleStatus.OPEN:
                return next_ == LegacyTagPolicyScheduleStatus.RESOLVED or next_ == LegacyTagPolicyScheduleStatus.REOPENED
            case LegacyTagPolicyScheduleStatus.IN_REVIEW:
                match next_:
                    case LegacyTagPolicyScheduleStatus.RESOLVED | LegacyTagPolicyScheduleStatus.REOPENED:
                        return True
                return False
            case LegacyTagPolicyScheduleStatus.RESOLVED:
                match next_:
                    case LegacyTagPolicyScheduleStatus.REOPENED | LegacyTagPolicyScheduleStatus.ARCHIVED:
                        return True
                return False
            case LegacyTagPolicyScheduleStatus.REOPENED:
                match next_:
                    case LegacyTagPolicyScheduleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyTagPolicyScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy tag policy schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_total(self) -> float:
        return round(float(self.created_at) - self.margin, 2)

    def copy(self) -> LegacyTagPolicySchedule:
        return LegacyTagPolicySchedule(
            code=self.code,
            name=self.name,
            margin=self.margin,
            partition=self.partition,
            phone=self.phone,
            watermark=self.watermark,
            created_at=self.created_at,
            unit=self.unit,
            timezone=self.timezone,
            quantity=self.quantity,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_legacy_tag_policy_schedule(code: str, name: str) -> LegacyTagPolicySchedule:
    """Starts a legacy tag policy schedule in status open."""
    return LegacyTagPolicySchedule(
        code=code,
        name=name,
        margin=0.0,
        partition="",
        phone="",
        watermark=0,
        created_at=0,
        unit="",
        timezone="",
        quantity=0,
        owner_team="",
        status=LegacyTagPolicyScheduleStatus.OPEN,
    )


class LegacyTagPolicyScheduleRule(Protocol):
    """A rule a legacy tag policy schedule must pass. Check returns its problems, or none."""

    def check(self, item: LegacyTagPolicySchedule) -> list[str]: ...


@dataclass
class LegacyTagPolicyScheduleRequiredNameRule:
    message: str

    def check(self, item: LegacyTagPolicySchedule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyTagPolicyScheduleNameLengthRule:
    max_length: int

    def check(self, item: LegacyTagPolicySchedule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyTagPolicyScheduleRequiredPhoneRule:
    message: str

    def check(self, item: LegacyTagPolicySchedule) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyTagPolicyScheduleRequiredPartitionRule:
    message: str

    def check(self, item: LegacyTagPolicySchedule) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyTagPolicyScheduleAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: LegacyTagPolicySchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is inconsistent"]
        return []


@dataclass
class LegacyTagPolicyScheduleValidator:
    """Runs every rule of a legacy tag policy schedule."""

    rules: list[LegacyTagPolicyScheduleRule]

    def validate(self, item: LegacyTagPolicySchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyTagPolicySchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyTagPolicySchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_tag_policy_schedule_validator() -> LegacyTagPolicyScheduleValidator:
    return LegacyTagPolicyScheduleValidator(
        rules=[LegacyTagPolicyScheduleRequiredNameRule(message="legacy tag policy schedule needs this field"), LegacyTagPolicyScheduleNameLengthRule(max_length=120), LegacyTagPolicyScheduleRequiredPhoneRule(message="legacy tag policy schedule needs a value"), LegacyTagPolicyScheduleRequiredPartitionRule(message="legacy tag policy schedule needs a value"), LegacyTagPolicyScheduleAllowedOwnerTeamRule(allowed=["global"])],
    )


class LegacyTagPolicyScheduleStore(Protocol):
    """Keeps legacy tag policy schedules by code."""

    def find(self, code: str) -> LegacyTagPolicySchedule | None: ...

    def save(self, item: LegacyTagPolicySchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyTagPolicySchedule]: ...


@dataclass
class MemoryLegacyTagPolicyScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyTagPolicySchedule]
    order: list[str]

    def find(self, code: str) -> LegacyTagPolicySchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyTagPolicySchedule) -> None:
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

    def list(self) -> list[LegacyTagPolicySchedule]:
        out: list[LegacyTagPolicySchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_tag_policy_schedule_store() -> LegacyTagPolicyScheduleStore:
    return MemoryLegacyTagPolicyScheduleStore(items={}, order=[])


@dataclass
class CachedLegacyTagPolicyScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyTagPolicyScheduleStore
    entries: dict[str, LegacyTagPolicySchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyTagPolicySchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyTagPolicySchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyTagPolicySchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyTagPolicySchedule]:
        return self.inner.list()


def new_cached_legacy_tag_policy_schedule_store(
    inner: MemoryLegacyTagPolicyScheduleStore,
    ttl: int,
    clock: Clock,
) -> LegacyTagPolicyScheduleStore:
    return CachedLegacyTagPolicyScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyTagPolicyScheduleQuery:
    """Selects legacy tag policy schedules. Empty fields match all."""

    unit: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyTagPolicySchedule) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyTagPolicySchedule]) -> list[LegacyTagPolicySchedule]:
        matched: list[LegacyTagPolicySchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_tag_policy_schedules(
    store: LegacyTagPolicyScheduleStore,
    query: LegacyTagPolicyScheduleQuery,
) -> list[LegacyTagPolicySchedule]:
    return query.apply(store.list())


@dataclass
class LegacyTagPolicyScheduleService:
    """Moves legacy tag policy schedules through their life cycle and keeps a journal of what it did."""

    store: LegacyTagPolicyScheduleStore
    validator: LegacyTagPolicyScheduleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy tag policy schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyTagPolicyScheduleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy tag policy schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyTagPolicyScheduleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_legacy_tag_policy_schedule_service(
    store: LegacyTagPolicyScheduleStore,
    clock: Clock,
) -> LegacyTagPolicyScheduleService:
    return LegacyTagPolicyScheduleService(
        store=store,
        validator=default_legacy_tag_policy_schedule_validator(),
        clock=clock,
        journal=[],
    )


def legacy_tag_policy_schedule_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def legacy_tag_policy_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96705.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96705.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_tag_policy_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
