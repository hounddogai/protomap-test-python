"""Legacy idle cluster tiers: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyIdleClusterTierStatus(StrEnum):
    """Where a legacy idle cluster tier is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyIdleClusterTier:
    """One legacy idle cluster tier, with what the planners need to act on it."""

    code: str
    name: str
    ratio: float
    column: str
    attributes: dict[str, str]
    channel: str
    batch_size: int
    version: int
    owner_id: str
    status: LegacyIdleClusterTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyIdleClusterTierStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyIdleClusterTierStatus) -> bool:
        match self.status:
            case LegacyIdleClusterTierStatus.PLANNED:
                match next_:
                    case LegacyIdleClusterTierStatus.IN_PROGRESS | LegacyIdleClusterTierStatus.CANCELLED:
                        return True
                return False
            case LegacyIdleClusterTierStatus.SCHEDULED:
                match next_:
                    case LegacyIdleClusterTierStatus.IN_PROGRESS | LegacyIdleClusterTierStatus.CANCELLED:
                        return True
                return False
            case LegacyIdleClusterTierStatus.IN_PROGRESS:
                return next_ == LegacyIdleClusterTierStatus.COMPLETED
            case LegacyIdleClusterTierStatus.COMPLETED:
                match next_:
                    case LegacyIdleClusterTierStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyIdleClusterTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy idle cluster tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_volume(self) -> float:
        return round(self.ratio * float(self.batch_size), 2)

    def copy(self) -> LegacyIdleClusterTier:
        return LegacyIdleClusterTier(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            column=self.column,
            attributes=self.attributes,
            channel=self.channel,
            batch_size=self.batch_size,
            version=self.version,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_legacy_idle_cluster_tier(code: str, name: str) -> LegacyIdleClusterTier:
    """Starts a legacy idle cluster tier in status planned."""
    return LegacyIdleClusterTier(
        code=code,
        name=name,
        ratio=0.0,
        column="",
        attributes={},
        channel="",
        batch_size=0,
        version=0,
        owner_id="",
        status=LegacyIdleClusterTierStatus.PLANNED,
    )


class LegacyIdleClusterTierRule(Protocol):
    """A rule a legacy idle cluster tier must pass. Check returns its problems, or none."""

    def check(self, item: LegacyIdleClusterTier) -> list[str]: ...


@dataclass
class LegacyIdleClusterTierCodePrefixRule:
    prefix: str

    def check(self, item: LegacyIdleClusterTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyIdleClusterTierCodeLengthRule:
    max_length: int

    def check(self, item: LegacyIdleClusterTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyIdleClusterTierVersionRangeRule:
    min: int
    max: int

    def check(self, item: LegacyIdleClusterTier) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyIdleClusterTierRequiredColumnRule:
    message: str

    def check(self, item: LegacyIdleClusterTier) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyIdleClusterTierChannelLengthRule:
    max_length: int

    def check(self, item: LegacyIdleClusterTier) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyIdleClusterTierValidator:
    """Runs every rule of a legacy idle cluster tier."""

    rules: list[LegacyIdleClusterTierRule]

    def validate(self, item: LegacyIdleClusterTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyIdleClusterTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyIdleClusterTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_idle_cluster_tier_validator() -> LegacyIdleClusterTierValidator:
    return LegacyIdleClusterTierValidator(
        rules=[LegacyIdleClusterTierCodePrefixRule(prefix="OPS"), LegacyIdleClusterTierCodeLengthRule(max_length=1000), LegacyIdleClusterTierVersionRangeRule(min=16, max=86400), LegacyIdleClusterTierRequiredColumnRule(message="legacy idle cluster tier needs an entry"), LegacyIdleClusterTierChannelLengthRule(max_length=120)],
    )


class LegacyIdleClusterTierStore(Protocol):
    """Keeps legacy idle cluster tiers by code."""

    def find(self, code: str) -> LegacyIdleClusterTier | None: ...

    def save(self, item: LegacyIdleClusterTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyIdleClusterTier]: ...


@dataclass
class MemoryLegacyIdleClusterTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyIdleClusterTier]
    order: list[str]

    def find(self, code: str) -> LegacyIdleClusterTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyIdleClusterTier) -> None:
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

    def list(self) -> list[LegacyIdleClusterTier]:
        out: list[LegacyIdleClusterTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_idle_cluster_tier_store() -> LegacyIdleClusterTierStore:
    return MemoryLegacyIdleClusterTierStore(items={}, order=[])


@dataclass
class CachedLegacyIdleClusterTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyIdleClusterTierStore
    entries: dict[str, LegacyIdleClusterTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyIdleClusterTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyIdleClusterTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyIdleClusterTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyIdleClusterTier]:
        return self.inner.list()


def new_cached_legacy_idle_cluster_tier_store(
    inner: MemoryLegacyIdleClusterTierStore,
    ttl: int,
    clock: Clock,
) -> LegacyIdleClusterTierStore:
    return CachedLegacyIdleClusterTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyIdleClusterTierQuery:
    """Selects legacy idle cluster tiers. Empty fields match all."""

    channel: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyIdleClusterTier) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyIdleClusterTier]) -> list[LegacyIdleClusterTier]:
        matched: list[LegacyIdleClusterTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_idle_cluster_tiers(
    store: LegacyIdleClusterTierStore,
    query: LegacyIdleClusterTierQuery,
) -> list[LegacyIdleClusterTier]:
    return query.apply(store.list())


@dataclass
class LegacyIdleClusterTierReport:
    """Totals of legacy idle cluster tiers by channel."""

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


def build_legacy_idle_cluster_tier_report(
    title: str,
    items: list[LegacyIdleClusterTier],
    clock: Clock,
) -> LegacyIdleClusterTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return LegacyIdleClusterTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyIdleClusterTierService:
    """Moves legacy idle cluster tiers through their life cycle and keeps a journal of what it did."""

    store: LegacyIdleClusterTierStore
    validator: LegacyIdleClusterTierValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy idle cluster tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyIdleClusterTierStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy idle cluster tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyIdleClusterTierStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_idle_cluster_tier_service(
    store: LegacyIdleClusterTierStore,
    clock: Clock,
) -> LegacyIdleClusterTierService:
    return LegacyIdleClusterTierService(
        store=store,
        validator=default_legacy_idle_cluster_tier_validator(),
        clock=clock,
        journal=[],
    )


def legacy_idle_cluster_tier_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def legacy_idle_cluster_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11854.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11854.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_idle_cluster_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
