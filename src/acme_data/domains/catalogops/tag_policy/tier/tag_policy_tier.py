"""Tag policy tiers: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TagPolicyTierStatus(StrEnum):
    """Where a tag policy tier is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TagPolicyTier:
    """One tag policy tier, with what the planners need to act on it."""

    code: str
    title: str
    approved: bool
    ceiling: float
    channel: str
    country: str
    maximum: float
    rate: float
    phone: str
    status: TagPolicyTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyTierStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyTierStatus) -> bool:
        match self.status:
            case TagPolicyTierStatus.IDLE:
                return next_ == TagPolicyTierStatus.READY
            case TagPolicyTierStatus.WARMING:
                return next_ == TagPolicyTierStatus.DRAINING
            case TagPolicyTierStatus.READY:
                return next_ == TagPolicyTierStatus.STOPPED
            case TagPolicyTierStatus.DRAINING:
                return next_ == TagPolicyTierStatus.STOPPED
        return False

    def move_to(self, next_: TagPolicyTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_total(self) -> float:
        return round(self.maximum + self.ceiling, 2)

    def copy(self) -> TagPolicyTier:
        return TagPolicyTier(
            code=self.code,
            title=self.title,
            approved=self.approved,
            ceiling=self.ceiling,
            channel=self.channel,
            country=self.country,
            maximum=self.maximum,
            rate=self.rate,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_tag_policy_tier(code: str, title: str) -> TagPolicyTier:
    """Starts a tag policy tier in status idle."""
    return TagPolicyTier(
        code=code,
        title=title,
        approved=False,
        ceiling=0.0,
        channel="",
        country="",
        maximum=0.0,
        rate=0.0,
        phone="",
        status=TagPolicyTierStatus.IDLE,
    )


class TagPolicyTierRule(Protocol):
    """A rule a tag policy tier must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyTier) -> list[str]: ...


@dataclass
class TagPolicyTierRequiredCountryRule:
    message: str

    def check(self, item: TagPolicyTier) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyTierApprovedGuardRule:
    limit: float

    def check(self, item: TagPolicyTier) -> list[str]:
        if item.approved and item.ceiling > self.limit:
            return [f"ceiling {item.ceiling} exceeds {self.limit} while approved"]
        return []


@dataclass
class TagPolicyTierRequiredChannelRule:
    message: str

    def check(self, item: TagPolicyTier) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyTierCountryLengthRule:
    max_length: int

    def check(self, item: TagPolicyTier) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyTierMaximumRangeRule:
    min: float
    max: float

    def check(self, item: TagPolicyTier) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class TagPolicyTierChannelLengthRule:
    max_length: int

    def check(self, item: TagPolicyTier) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyTierValidator:
    """Runs every rule of a tag policy tier."""

    rules: list[TagPolicyTierRule]

    def validate(self, item: TagPolicyTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_tier_validator() -> TagPolicyTierValidator:
    return TagPolicyTierValidator(
        rules=[TagPolicyTierRequiredCountryRule(message="tag policy tier needs this field"), TagPolicyTierApprovedGuardRule(limit=6.9), TagPolicyTierRequiredChannelRule(message="tag policy tier needs a value"), TagPolicyTierCountryLengthRule(max_length=3600), TagPolicyTierMaximumRangeRule(min=6.2, max=661.3), TagPolicyTierChannelLengthRule(max_length=255)],
    )


class TagPolicyTierStore(Protocol):
    """Keeps tag policy tiers by code."""

    def find(self, code: str) -> TagPolicyTier | None: ...

    def save(self, item: TagPolicyTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyTier]: ...


@dataclass
class MemoryTagPolicyTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyTier]
    order: list[str]

    def find(self, code: str) -> TagPolicyTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyTier) -> None:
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

    def list(self) -> list[TagPolicyTier]:
        out: list[TagPolicyTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_tier_store() -> TagPolicyTierStore:
    return MemoryTagPolicyTierStore(items={}, order=[])


@dataclass
class CachedTagPolicyTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyTierStore
    entries: dict[str, TagPolicyTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyTier]:
        return self.inner.list()


def new_cached_tag_policy_tier_store(inner: MemoryTagPolicyTierStore, ttl: int, clock: Clock) -> TagPolicyTierStore:
    return CachedTagPolicyTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyTierQuery:
    """Selects tag policy tiers. Empty fields match all."""

    channel: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyTier) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyTier]) -> list[TagPolicyTier]:
        matched: list[TagPolicyTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_tiers(store: TagPolicyTierStore, query: TagPolicyTierQuery) -> list[TagPolicyTier]:
    return query.apply(store.list())


@dataclass
class TagPolicyTierReport:
    """Totals of tag policy tiers by channel."""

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


def build_tag_policy_tier_report(title: str, items: list[TagPolicyTier], clock: Clock) -> TagPolicyTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return TagPolicyTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_tag_policy_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tag_policy_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71956.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71956.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tag_policy_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
