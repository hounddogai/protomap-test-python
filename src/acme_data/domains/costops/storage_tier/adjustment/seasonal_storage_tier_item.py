"""Seasonal storage tier items: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalStorageTierItemStatus(StrEnum):
    """Where a seasonal storage tier item is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalStorageTierItem:
    """The record of a seasonal storage tier item and its current status."""

    code: str
    label: str
    updated_at: int
    ratio: float
    expires_at: int
    job_id: str
    amount: float
    archived: bool
    contact_email: str
    created_at: int
    threshold: float
    status: SeasonalStorageTierItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalStorageTierItemStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalStorageTierItemStatus) -> bool:
        match self.status:
            case SeasonalStorageTierItemStatus.PROPOSED:
                match next_:
                    case SeasonalStorageTierItemStatus.REJECTED:
                        return True
                return False
            case SeasonalStorageTierItemStatus.APPROVED:
                match next_:
                    case SeasonalStorageTierItemStatus.REJECTED | SeasonalStorageTierItemStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalStorageTierItemStatus.REJECTED:
                match next_:
                    case SeasonalStorageTierItemStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalStorageTierItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal storage tier item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'seasonal storage tier item'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.ratio - float(self.expires_at), 2)

    def copy(self) -> SeasonalStorageTierItem:
        return SeasonalStorageTierItem(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            ratio=self.ratio,
            expires_at=self.expires_at,
            job_id=self.job_id,
            amount=self.amount,
            archived=self.archived,
            contact_email=self.contact_email,
            created_at=self.created_at,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_storage_tier_item(code: str, label: str) -> SeasonalStorageTierItem:
    """Starts a seasonal storage tier item in status proposed."""
    return SeasonalStorageTierItem(
        code=code,
        label=label,
        updated_at=0,
        ratio=0.0,
        expires_at=0,
        job_id="",
        amount=0.0,
        archived=False,
        contact_email="",
        created_at=0,
        threshold=0.0,
        status=SeasonalStorageTierItemStatus.PROPOSED,
    )


class SeasonalStorageTierItemRule(Protocol):
    """A rule a seasonal storage tier item must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalStorageTierItem) -> list[str]: ...


@dataclass
class SeasonalStorageTierItemLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalStorageTierItem) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalStorageTierItemContactEmailLengthRule:
    max_length: int

    def check(self, item: SeasonalStorageTierItem) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalStorageTierItemRatioRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalStorageTierItem) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class SeasonalStorageTierItemUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalStorageTierItem) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class SeasonalStorageTierItemArchivedGuardRule:
    limit: int

    def check(self, item: SeasonalStorageTierItem) -> list[str]:
        if item.archived and item.updated_at > self.limit:
            return [f"updated at {item.updated_at} exceeds {self.limit} while archived"]
        return []


@dataclass
class SeasonalStorageTierItemValidator:
    """Runs every rule of a seasonal storage tier item."""

    rules: list[SeasonalStorageTierItemRule]

    def validate(self, item: SeasonalStorageTierItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalStorageTierItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalStorageTierItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_storage_tier_item_validator() -> SeasonalStorageTierItemValidator:
    return SeasonalStorageTierItemValidator(
        rules=[SeasonalStorageTierItemLabelLengthRule(max_length=80), SeasonalStorageTierItemContactEmailLengthRule(max_length=32), SeasonalStorageTierItemRatioRangeRule(min=4.3, max=3794.7), SeasonalStorageTierItemUpdatedAtRangeRule(min=255, max=1000), SeasonalStorageTierItemArchivedGuardRule(limit=1000)],
    )


class SeasonalStorageTierItemStore(Protocol):
    """Keeps seasonal storage tier items by code."""

    def find(self, code: str) -> SeasonalStorageTierItem | None: ...

    def save(self, item: SeasonalStorageTierItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalStorageTierItem]: ...


@dataclass
class MemorySeasonalStorageTierItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalStorageTierItem]
    order: list[str]

    def find(self, code: str) -> SeasonalStorageTierItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalStorageTierItem) -> None:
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

    def list(self) -> list[SeasonalStorageTierItem]:
        out: list[SeasonalStorageTierItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_storage_tier_item_store() -> SeasonalStorageTierItemStore:
    return MemorySeasonalStorageTierItemStore(items={}, order=[])


@dataclass
class CachedSeasonalStorageTierItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalStorageTierItemStore
    entries: dict[str, SeasonalStorageTierItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalStorageTierItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalStorageTierItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalStorageTierItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalStorageTierItem]:
        return self.inner.list()


def new_cached_seasonal_storage_tier_item_store(
    inner: MemorySeasonalStorageTierItemStore,
    ttl: int,
    clock: Clock,
) -> SeasonalStorageTierItemStore:
    return CachedSeasonalStorageTierItemStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalStorageTierItemQuery:
    """Selects seasonal storage tier items. Empty fields match all."""

    label: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalStorageTierItem) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalStorageTierItem]) -> list[SeasonalStorageTierItem]:
        matched: list[SeasonalStorageTierItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_storage_tier_items(
    store: SeasonalStorageTierItemStore,
    query: SeasonalStorageTierItemQuery,
) -> list[SeasonalStorageTierItem]:
    return query.apply(store.list())


class SeasonalStorageTierItemAdjuster(Protocol):
    """One step of the seasonal storage tier item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalStorageTierItem, value: float) -> float: ...


@dataclass
class PercentSeasonalStorageTierItemAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalStorageTierItem, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelSeasonalStorageTierItemAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SeasonalStorageTierItem, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapSeasonalStorageTierItemAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalStorageTierItem, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalStorageTierItemAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: SeasonalStorageTierItem, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class SeasonalStorageTierItemEngine:
    """Runs the seasonal storage tier item steps in order and keeps a trace of each."""

    steps: list[SeasonalStorageTierItemAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalStorageTierItem) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[SeasonalStorageTierItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_storage_tier_item_engine() -> SeasonalStorageTierItemEngine:
    return SeasonalStorageTierItemEngine(
        steps=[PercentSeasonalStorageTierItemAdjuster(percent=2.9), LabelSeasonalStorageTierItemAdjuster(factors={"online": 0.81}), CapSeasonalStorageTierItemAdjuster(cap=10762.0), SeasonalStorageTierItemAmountOffsetAdjuster(weight=0.35)],
        trace=[],
        floor=1.0,
        ceiling=12037.5,
    )


@dataclass
class SeasonalStorageTierItemReport:
    """Totals of seasonal storage tier items by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_seasonal_storage_tier_item_report(
    title: str,
    items: list[SeasonalStorageTierItem],
    clock: Clock,
) -> SeasonalStorageTierItemReport:
    groups: dict[str, list[SeasonalStorageTierItem]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalStorageTierItem] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return SeasonalStorageTierItemReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalStorageTierItemCoordinator:
    """Moves seasonal storage tier items through their life cycle and keeps a journal of what it did."""

    store: SeasonalStorageTierItemStore
    validator: SeasonalStorageTierItemValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalStorageTierItemEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal storage tier item {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalStorageTierItemStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal storage tier item {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalStorageTierItemStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal storage tier item {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_storage_tier_item_coordinator(
    store: SeasonalStorageTierItemStore,
    clock: Clock,
) -> SeasonalStorageTierItemCoordinator:
    return SeasonalStorageTierItemCoordinator(
        store=store,
        validator=default_seasonal_storage_tier_item_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_storage_tier_item_engine(),
    )


def seasonal_storage_tier_item_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def seasonal_storage_tier_item_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 25103.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 25103.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_seasonal_storage_tier_item(score: float) -> str:
    """Names the band a seasonal storage tier item score falls in."""
    if score < 16.8:
        return "elevated"
    if score < 35.3:
        return "critical"
    if score < 58.1:
        return "high"
    return "watch"


def probe_seasonal_storage_tier_item() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-storage-tier-item")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
