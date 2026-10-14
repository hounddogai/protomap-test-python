"""Masking rule rollups: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MaskingRuleRollupStatus(StrEnum):
    """Where a masking rule rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MaskingRuleRollup:
    """One masking rule rollup, with what the planners need to act on it."""

    code: str
    title: str
    sequence: int
    quantity: int
    owner_team: str
    attempts: int
    status: MaskingRuleRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleRollupStatus) -> bool:
        match self.status:
            case MaskingRuleRollupStatus.DRAFT:
                match next_:
                    case MaskingRuleRollupStatus.SUSPENDED | MaskingRuleRollupStatus.CLOSED:
                        return True
                return False
            case MaskingRuleRollupStatus.PENDING:
                match next_:
                    case MaskingRuleRollupStatus.SUSPENDED | MaskingRuleRollupStatus.CLOSED:
                        return True
                return False
            case MaskingRuleRollupStatus.ACTIVE:
                return next_ == MaskingRuleRollupStatus.SUSPENDED or next_ == MaskingRuleRollupStatus.CLOSED
            case MaskingRuleRollupStatus.SUSPENDED:
                match next_:
                    case MaskingRuleRollupStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: MaskingRuleRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_exposure(self) -> float:
        return round(float(self.quantity) * float(self.sequence), 2)

    def copy(self) -> MaskingRuleRollup:
        return MaskingRuleRollup(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            quantity=self.quantity,
            owner_team=self.owner_team,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_masking_rule_rollup(code: str, title: str) -> MaskingRuleRollup:
    """Starts a masking rule rollup in status draft."""
    return MaskingRuleRollup(
        code=code,
        title=title,
        sequence=0,
        quantity=0,
        owner_team="",
        attempts=0,
        status=MaskingRuleRollupStatus.DRAFT,
    )


class MaskingRuleRollupRule(Protocol):
    """A rule a masking rule rollup must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleRollup) -> list[str]: ...


@dataclass
class MaskingRuleRollupRequiredTitleRule:
    message: str

    def check(self, item: MaskingRuleRollup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleRollupAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: MaskingRuleRollup) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MaskingRuleRollupCodePrefixRule:
    prefix: str

    def check(self, item: MaskingRuleRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MaskingRuleRollupOwnerTeamLengthRule:
    max_length: int

    def check(self, item: MaskingRuleRollup) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleRollupValidator:
    """Runs every rule of a masking rule rollup."""

    rules: list[MaskingRuleRollupRule]

    def validate(self, item: MaskingRuleRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MaskingRuleRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_rollup_validator() -> MaskingRuleRollupValidator:
    return MaskingRuleRollupValidator(
        rules=[MaskingRuleRollupRequiredTitleRule(message="masking rule rollup needs this field"), MaskingRuleRollupAttemptsRangeRule(min=64, max=120), MaskingRuleRollupCodePrefixRule(prefix="OPS"), MaskingRuleRollupOwnerTeamLengthRule(max_length=255)],
    )


class MaskingRuleRollupStore(Protocol):
    """Keeps masking rule rollups by code."""

    def find(self, code: str) -> MaskingRuleRollup | None: ...

    def save(self, item: MaskingRuleRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleRollup]: ...


@dataclass
class MemoryMaskingRuleRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleRollup]
    order: list[str]

    def find(self, code: str) -> MaskingRuleRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleRollup) -> None:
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

    def list(self) -> list[MaskingRuleRollup]:
        out: list[MaskingRuleRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_rollup_store() -> MaskingRuleRollupStore:
    return MemoryMaskingRuleRollupStore(items={}, order=[])


@dataclass
class CachedMaskingRuleRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleRollupStore
    entries: dict[str, MaskingRuleRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleRollup]:
        return self.inner.list()


def new_cached_masking_rule_rollup_store(
    inner: MemoryMaskingRuleRollupStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleRollupStore:
    return CachedMaskingRuleRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MaskingRuleRollupQuery:
    """Selects masking rule rollups. Empty fields match all."""

    owner_team: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleRollup) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleRollup]) -> list[MaskingRuleRollup]:
        matched: list[MaskingRuleRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_rollups(
    store: MaskingRuleRollupStore,
    query: MaskingRuleRollupQuery,
) -> list[MaskingRuleRollup]:
    return query.apply(store.list())


@dataclass
class MaskingRuleRollupReport:
    """Totals of masking rule rollups by owner team."""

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


def build_masking_rule_rollup_report(
    title: str,
    items: list[MaskingRuleRollup],
    clock: Clock,
) -> MaskingRuleRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return MaskingRuleRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def masking_rule_rollup_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_masking_rule_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def masking_rule_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
