"""Strict rule set profiles: the record, its validation rules, stores, reports, and policies."""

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


class StrictRuleSetProfileStatus(StrEnum):
    """Where a strict rule set profile is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictRuleSetProfile:
    """A strict rule set profile as the rule set team keeps it."""

    code: str
    label: str
    segment: str
    window_days: int
    reviewer: str
    locale: str
    ends_at: int
    limit: int
    archived: bool
    category: str
    quantity: int
    status: StrictRuleSetProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictRuleSetProfileStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictRuleSetProfileStatus) -> bool:
        match self.status:
            case StrictRuleSetProfileStatus.NEW:
                match next_:
                    case StrictRuleSetProfileStatus.QUEUED:
                        return True
                return False
            case StrictRuleSetProfileStatus.QUEUED:
                return next_ == StrictRuleSetProfileStatus.RUNNING or next_ == StrictRuleSetProfileStatus.DONE
            case StrictRuleSetProfileStatus.RUNNING:
                return next_ == StrictRuleSetProfileStatus.DONE or next_ == StrictRuleSetProfileStatus.FAILED
            case StrictRuleSetProfileStatus.DONE:
                return next_ == StrictRuleSetProfileStatus.FAILED
        return False

    def move_to(self, next_: StrictRuleSetProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict rule set profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_volume(self) -> float:
        return round(float(self.quantity) - float(self.limit), 2)

    def copy(self) -> StrictRuleSetProfile:
        return StrictRuleSetProfile(
            code=self.code,
            label=self.label,
            segment=self.segment,
            window_days=self.window_days,
            reviewer=self.reviewer,
            locale=self.locale,
            ends_at=self.ends_at,
            limit=self.limit,
            archived=self.archived,
            category=self.category,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_strict_rule_set_profile(code: str, label: str) -> StrictRuleSetProfile:
    """Starts a strict rule set profile in status new."""
    return StrictRuleSetProfile(
        code=code,
        label=label,
        segment="",
        window_days=0,
        reviewer="",
        locale="",
        ends_at=0,
        limit=0,
        archived=False,
        category="",
        quantity=0,
        status=StrictRuleSetProfileStatus.NEW,
    )


class StrictRuleSetProfileRule(Protocol):
    """A rule a strict rule set profile must pass. Check returns its problems, or none."""

    def check(self, item: StrictRuleSetProfile) -> list[str]: ...


@dataclass
class StrictRuleSetProfileEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: StrictRuleSetProfile) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictRuleSetProfileCodePrefixRule:
    prefix: str

    def check(self, item: StrictRuleSetProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictRuleSetProfileAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: StrictRuleSetProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is too long"]
        return []


@dataclass
class StrictRuleSetProfileSegmentLengthRule:
    max_length: int

    def check(self, item: StrictRuleSetProfile) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictRuleSetProfileRequiredCodeRule:
    message: str

    def check(self, item: StrictRuleSetProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictRuleSetProfileValidator:
    """Runs every rule of a strict rule set profile."""

    rules: list[StrictRuleSetProfileRule]

    def validate(self, item: StrictRuleSetProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictRuleSetProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictRuleSetProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_rule_set_profile_validator() -> StrictRuleSetProfileValidator:
    return StrictRuleSetProfileValidator(
        rules=[StrictRuleSetProfileEndsAtRangeRule(min=32, max=32), StrictRuleSetProfileCodePrefixRule(prefix="Q"), StrictRuleSetProfileAllowedReviewerRule(allowed=[]), StrictRuleSetProfileSegmentLengthRule(max_length=16), StrictRuleSetProfileRequiredCodeRule(message="strict rule set profile needs an entry")],
    )


class StrictRuleSetProfileStore(Protocol):
    """Keeps strict rule set profiles by code."""

    def find(self, code: str) -> StrictRuleSetProfile | None: ...

    def save(self, item: StrictRuleSetProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictRuleSetProfile]: ...


@dataclass
class MemoryStrictRuleSetProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictRuleSetProfile]
    order: list[str]

    def find(self, code: str) -> StrictRuleSetProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictRuleSetProfile) -> None:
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

    def list(self) -> list[StrictRuleSetProfile]:
        out: list[StrictRuleSetProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_rule_set_profile_store() -> StrictRuleSetProfileStore:
    return MemoryStrictRuleSetProfileStore(items={}, order=[])


@dataclass
class CachedStrictRuleSetProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictRuleSetProfileStore
    entries: dict[str, StrictRuleSetProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictRuleSetProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictRuleSetProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictRuleSetProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictRuleSetProfile]:
        return self.inner.list()


def new_cached_strict_rule_set_profile_store(
    inner: MemoryStrictRuleSetProfileStore,
    ttl: int,
    clock: Clock,
) -> StrictRuleSetProfileStore:
    return CachedStrictRuleSetProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictRuleSetProfileQuery:
    """Selects strict rule set profiles. Empty fields match all."""

    segment: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictRuleSetProfile) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictRuleSetProfile]) -> list[StrictRuleSetProfile]:
        matched: list[StrictRuleSetProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_rule_set_profiles(
    store: StrictRuleSetProfileStore,
    query: StrictRuleSetProfileQuery,
) -> list[StrictRuleSetProfile]:
    return query.apply(store.list())


@dataclass
class StrictRuleSetProfileReport:
    """Totals of strict rule set profiles by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_strict_rule_set_profile_report(
    title: str,
    items: list[StrictRuleSetProfile],
    clock: Clock,
) -> StrictRuleSetProfileReport:
    groups: dict[str, list[StrictRuleSetProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictRuleSetProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return StrictRuleSetProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_strict_rule_set_profile_code(code: str) -> str:
    """Puts a strict rule set profile code in its canonical SRSP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRSP-"):
        return clean
    return f"SRSP-{clean.replace(' ', '-')}"


def strict_rule_set_profile_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def strict_rule_set_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 73862.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 73862.0:
            break
        spent += amount
        accepted += 1
    return accepted
