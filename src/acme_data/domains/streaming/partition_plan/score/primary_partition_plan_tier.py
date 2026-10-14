"""Primary partition plan tiers: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryPartitionPlanTierStatus(StrEnum):
    """Where a primary partition plan tier is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryPartitionPlanTier:
    """A primary partition plan tier. Its code is unique within a tenant."""

    code: str
    title: str
    discount: float
    external_ref: str
    owner_id: str
    country: str
    status: PrimaryPartitionPlanTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryPartitionPlanTierStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryPartitionPlanTierStatus) -> bool:
        match self.status:
            case PrimaryPartitionPlanTierStatus.DRAFT:
                match next_:
                    case PrimaryPartitionPlanTierStatus.CLOSED:
                        return True
                return False
            case PrimaryPartitionPlanTierStatus.PENDING:
                return next_ == PrimaryPartitionPlanTierStatus.ACTIVE or next_ == PrimaryPartitionPlanTierStatus.SUSPENDED
            case PrimaryPartitionPlanTierStatus.ACTIVE:
                return next_ == PrimaryPartitionPlanTierStatus.SUSPENDED or next_ == PrimaryPartitionPlanTierStatus.CLOSED
            case PrimaryPartitionPlanTierStatus.SUSPENDED:
                return next_ == PrimaryPartitionPlanTierStatus.CLOSED
        return False

    def move_to(self, next_: PrimaryPartitionPlanTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary partition plan tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> PrimaryPartitionPlanTier:
        return PrimaryPartitionPlanTier(
            code=self.code,
            title=self.title,
            discount=self.discount,
            external_ref=self.external_ref,
            owner_id=self.owner_id,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_primary_partition_plan_tier(code: str, title: str) -> PrimaryPartitionPlanTier:
    """Starts a primary partition plan tier in status draft."""
    return PrimaryPartitionPlanTier(
        code=code,
        title=title,
        discount=0.0,
        external_ref="",
        owner_id="",
        country="",
        status=PrimaryPartitionPlanTierStatus.DRAFT,
    )


class PrimaryPartitionPlanTierRule(Protocol):
    """A rule a primary partition plan tier must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryPartitionPlanTier) -> list[str]: ...


@dataclass
class PrimaryPartitionPlanTierRequiredOwnerIdRule:
    message: str

    def check(self, item: PrimaryPartitionPlanTier) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryPartitionPlanTierOwnerIdLengthRule:
    max_length: int

    def check(self, item: PrimaryPartitionPlanTier) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryPartitionPlanTierCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryPartitionPlanTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryPartitionPlanTierCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryPartitionPlanTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryPartitionPlanTierRequiredTitleRule:
    message: str

    def check(self, item: PrimaryPartitionPlanTier) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryPartitionPlanTierTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryPartitionPlanTier) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryPartitionPlanTierValidator:
    """Runs every rule of a primary partition plan tier."""

    rules: list[PrimaryPartitionPlanTierRule]

    def validate(self, item: PrimaryPartitionPlanTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryPartitionPlanTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryPartitionPlanTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_partition_plan_tier_validator() -> PrimaryPartitionPlanTierValidator:
    return PrimaryPartitionPlanTierValidator(
        rules=[PrimaryPartitionPlanTierRequiredOwnerIdRule(message="primary partition plan tier needs this field"), PrimaryPartitionPlanTierOwnerIdLengthRule(max_length=86400), PrimaryPartitionPlanTierCodeLengthRule(max_length=86400), PrimaryPartitionPlanTierCodePrefixRule(prefix="ACM"), PrimaryPartitionPlanTierRequiredTitleRule(message="primary partition plan tier needs an entry"), PrimaryPartitionPlanTierTitleLengthRule(max_length=255)],
    )


class PrimaryPartitionPlanTierStore(Protocol):
    """Keeps primary partition plan tiers by code."""

    def find(self, code: str) -> PrimaryPartitionPlanTier | None: ...

    def save(self, item: PrimaryPartitionPlanTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryPartitionPlanTier]: ...


@dataclass
class MemoryPrimaryPartitionPlanTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryPartitionPlanTier]
    order: list[str]

    def find(self, code: str) -> PrimaryPartitionPlanTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryPartitionPlanTier) -> None:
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

    def list(self) -> list[PrimaryPartitionPlanTier]:
        out: list[PrimaryPartitionPlanTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_partition_plan_tier_store() -> PrimaryPartitionPlanTierStore:
    return MemoryPrimaryPartitionPlanTierStore(items={}, order=[])


@dataclass
class CachedPrimaryPartitionPlanTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryPartitionPlanTierStore
    entries: dict[str, PrimaryPartitionPlanTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryPartitionPlanTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryPartitionPlanTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryPartitionPlanTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryPartitionPlanTier]:
        return self.inner.list()


def new_cached_primary_partition_plan_tier_store(
    inner: MemoryPrimaryPartitionPlanTierStore,
    ttl: int,
    clock: Clock,
) -> PrimaryPartitionPlanTierStore:
    return CachedPrimaryPartitionPlanTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryPartitionPlanTierQuery:
    """Selects primary partition plan tiers. Empty fields match all."""

    country: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryPartitionPlanTier) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryPartitionPlanTier]) -> list[PrimaryPartitionPlanTier]:
        matched: list[PrimaryPartitionPlanTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_partition_plan_tiers(
    store: PrimaryPartitionPlanTierStore,
    query: PrimaryPartitionPlanTierQuery,
) -> list[PrimaryPartitionPlanTier]:
    return query.apply(store.list())


class PrimaryPartitionPlanTierStep(Protocol):
    """One step of the primary partition plan tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryPartitionPlanTier, value: float) -> float: ...


@dataclass
class FlaggedPrimaryPartitionPlanTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryPartitionPlanTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPrimaryPartitionPlanTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryPartitionPlanTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CountryPrimaryPartitionPlanTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: PrimaryPartitionPlanTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryPartitionPlanTierEngine:
    """Runs the primary partition plan tier steps in order and keeps a trace of each."""

    steps: list[PrimaryPartitionPlanTierStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryPartitionPlanTier) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[PrimaryPartitionPlanTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_partition_plan_tier_engine(flags: Registry) -> PrimaryPartitionPlanTierEngine:
    return PrimaryPartitionPlanTierEngine(
        steps=[FlaggedPrimaryPartitionPlanTierAdjuster(flags=flags, flag="primary-partition-plan-tier-strict", percent=0.2), MinimumPrimaryPartitionPlanTierAdjuster(minimum=18.6), CountryPrimaryPartitionPlanTierAdjuster(factors={"south": 0.77})],
        trace=[],
        floor=4.9,
        ceiling=58243.5,
    )


@dataclass
class PrimaryPartitionPlanTierReport:
    """Totals of primary partition plan tiers by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_primary_partition_plan_tier_report(
    title: str,
    items: list[PrimaryPartitionPlanTier],
    clock: Clock,
) -> PrimaryPartitionPlanTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryPartitionPlanTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryPartitionPlanTierManager:
    """Moves primary partition plan tiers through their life cycle and keeps a journal of what it did."""

    store: PrimaryPartitionPlanTierStore
    validator: PrimaryPartitionPlanTierValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryPartitionPlanTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary partition plan tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryPartitionPlanTierStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary partition plan tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryPartitionPlanTierStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary partition plan tier {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_primary_partition_plan_tier_manager(
    store: PrimaryPartitionPlanTierStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryPartitionPlanTierManager:
    return PrimaryPartitionPlanTierManager(
        store=store,
        validator=default_primary_partition_plan_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_partition_plan_tier_engine(flags),
    )


def normalize_primary_partition_plan_tier_code(code: str) -> str:
    """Puts a primary partition plan tier code in its canonical PPPT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPPT-"):
        return clean
    return f"PPPT-{clean.replace(' ', '-')}"


def primary_partition_plan_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
