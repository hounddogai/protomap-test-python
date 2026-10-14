"""Capped cache entry slots: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.score.cache_entry_score import classify_cache_entry_score
from acme_data.domains.semantic.cache_entry.score.cache_entry_slot import CacheEntrySlot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedCacheEntrySlotStatus(StrEnum):
    """Where a capped cache entry slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedCacheEntrySlot:
    """A capped cache entry slot. Its code is unique within a tenant."""

    code: str
    title: str
    rate: float
    revision: int
    accuracy: float
    amount: float
    ceiling: float
    owner_team: str
    status: CappedCacheEntrySlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCacheEntrySlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedCacheEntrySlotStatus) -> bool:
        match self.status:
            case CappedCacheEntrySlotStatus.DRAFT:
                match next_:
                    case CappedCacheEntrySlotStatus.PENDING | CappedCacheEntrySlotStatus.ACTIVE:
                        return True
                return False
            case CappedCacheEntrySlotStatus.PENDING:
                match next_:
                    case CappedCacheEntrySlotStatus.ACTIVE:
                        return True
                return False
            case CappedCacheEntrySlotStatus.ACTIVE:
                return next_ == CappedCacheEntrySlotStatus.CLOSED
            case CappedCacheEntrySlotStatus.SUSPENDED:
                return next_ == CappedCacheEntrySlotStatus.CLOSED
        return False

    def move_to(self, next_: CappedCacheEntrySlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped cache entry slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_load(self) -> float:
        return round(self.rate - float(self.revision), 2)

    def copy(self) -> CappedCacheEntrySlot:
        return CappedCacheEntrySlot(
            code=self.code,
            title=self.title,
            rate=self.rate,
            revision=self.revision,
            accuracy=self.accuracy,
            amount=self.amount,
            ceiling=self.ceiling,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_capped_cache_entry_slot(code: str, title: str) -> CappedCacheEntrySlot:
    """Starts a capped cache entry slot in status draft."""
    return CappedCacheEntrySlot(
        code=code,
        title=title,
        rate=0.0,
        revision=0,
        accuracy=0.0,
        amount=0.0,
        ceiling=0.0,
        owner_team="",
        status=CappedCacheEntrySlotStatus.DRAFT,
    )


class CappedCacheEntrySlotRule(Protocol):
    """A rule a capped cache entry slot must pass. Check returns its problems, or none."""

    def check(self, item: CappedCacheEntrySlot) -> list[str]: ...


@dataclass
class CappedCacheEntrySlotRequiredOwnerTeamRule:
    message: str

    def check(self, item: CappedCacheEntrySlot) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCacheEntrySlotRequiredTitleRule:
    message: str

    def check(self, item: CappedCacheEntrySlot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCacheEntrySlotCodePrefixRule:
    prefix: str

    def check(self, item: CappedCacheEntrySlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedCacheEntrySlotTitleLengthRule:
    max_length: int

    def check(self, item: CappedCacheEntrySlot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCacheEntrySlotRateRangeRule:
    min: float
    max: float

    def check(self, item: CappedCacheEntrySlot) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedCacheEntrySlotValidator:
    """Runs every rule of a capped cache entry slot."""

    rules: list[CappedCacheEntrySlotRule]

    def validate(self, item: CappedCacheEntrySlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedCacheEntrySlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCacheEntrySlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_cache_entry_slot_validator() -> CappedCacheEntrySlotValidator:
    return CappedCacheEntrySlotValidator(
        rules=[CappedCacheEntrySlotRequiredOwnerTeamRule(message="capped cache entry slot needs this field"), CappedCacheEntrySlotRequiredTitleRule(message="capped cache entry slot needs this field"), CappedCacheEntrySlotCodePrefixRule(prefix="Q"), CappedCacheEntrySlotTitleLengthRule(max_length=255), CappedCacheEntrySlotRateRangeRule(min=0.6, max=956.7)],
    )


@dataclass
class CappedCacheEntrySlotReport:
    """Totals of capped cache entry slots by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_capped_cache_entry_slot_report(
    title: str,
    items: list[CappedCacheEntrySlot],
    clock: Clock,
) -> CappedCacheEntrySlotReport:
    groups: dict[str, list[CappedCacheEntrySlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedCacheEntrySlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return CappedCacheEntrySlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_cache_entry_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def capped_cache_entry_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_cache_entry_slots_for_slot(items: list[CacheEntrySlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_capped_cache_entry_slots_from_slot(items: list[CacheEntrySlot]) -> list[CappedCacheEntrySlot]:
    out: list[CappedCacheEntrySlot] = []
    for item in items:
        derived = new_capped_cache_entry_slot(item.code + "-copy", item.label())
        out.append(derived)
    return out


def compute_capped_cache_entry_slot(item: CappedCacheEntrySlot) -> str:
    return classify_cache_entry_score(item.adjusted_load())
