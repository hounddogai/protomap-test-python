"""Tiered view exceptions: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredViewExceptionStatus(StrEnum):
    """Where a tiered view exception is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredViewException:
    """A tiered view exception as the view team keeps it."""

    code: str
    title: str
    description: str
    grace_days: int
    partition: str
    pinned: bool
    active: bool
    owner_team: str
    batch_size: int
    dataset_id: str
    minimum: float
    status: TieredViewExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredViewExceptionStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredViewExceptionStatus) -> bool:
        match self.status:
            case TieredViewExceptionStatus.DRAFT:
                match next_:
                    case TieredViewExceptionStatus.ACTIVE:
                        return True
                return False
            case TieredViewExceptionStatus.PENDING:
                match next_:
                    case TieredViewExceptionStatus.ACTIVE | TieredViewExceptionStatus.SUSPENDED:
                        return True
                return False
            case TieredViewExceptionStatus.ACTIVE:
                match next_:
                    case TieredViewExceptionStatus.SUSPENDED:
                        return True
                return False
            case TieredViewExceptionStatus.SUSPENDED:
                return next_ == TieredViewExceptionStatus.CLOSED
        return False

    def move_to(self, next_: TieredViewExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered view exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered view exception'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.batch_size) + float(self.grace_days), 2)

    def copy(self) -> TieredViewException:
        return TieredViewException(
            code=self.code,
            title=self.title,
            description=self.description,
            grace_days=self.grace_days,
            partition=self.partition,
            pinned=self.pinned,
            active=self.active,
            owner_team=self.owner_team,
            batch_size=self.batch_size,
            dataset_id=self.dataset_id,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_tiered_view_exception(code: str, title: str) -> TieredViewException:
    """Starts a tiered view exception in status draft."""
    return TieredViewException(
        code=code,
        title=title,
        description="",
        grace_days=0,
        partition="",
        pinned=False,
        active=False,
        owner_team="",
        batch_size=0,
        dataset_id="",
        minimum=0.0,
        status=TieredViewExceptionStatus.DRAFT,
    )


class TieredViewExceptionRule(Protocol):
    """A rule a tiered view exception must pass. Check returns its problems, or none."""

    def check(self, item: TieredViewException) -> list[str]: ...


@dataclass
class TieredViewExceptionPinnedGuardRule:
    limit: int

    def check(self, item: TieredViewException) -> list[str]:
        if item.pinned and item.grace_days > self.limit:
            return [f"grace days {item.grace_days} exceeds {self.limit} while pinned"]
        return []


@dataclass
class TieredViewExceptionPartitionLengthRule:
    max_length: int

    def check(self, item: TieredViewException) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredViewExceptionRequiredCodeRule:
    message: str

    def check(self, item: TieredViewException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredViewExceptionRequiredDescriptionRule:
    message: str

    def check(self, item: TieredViewException) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredViewExceptionAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: TieredViewException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is not allowed"]
        return []


@dataclass
class TieredViewExceptionValidator:
    """Runs every rule of a tiered view exception."""

    rules: list[TieredViewExceptionRule]

    def validate(self, item: TieredViewException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredViewException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredViewException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_view_exception_validator() -> TieredViewExceptionValidator:
    return TieredViewExceptionValidator(
        rules=[TieredViewExceptionPinnedGuardRule(limit=120), TieredViewExceptionPartitionLengthRule(max_length=120), TieredViewExceptionRequiredCodeRule(message="tiered view exception needs this field"), TieredViewExceptionRequiredDescriptionRule(message="tiered view exception needs this field"), TieredViewExceptionAllowedOwnerTeamRule(allowed=[])],
    )


class TieredViewExceptionStore(Protocol):
    """Keeps tiered view exceptions by code."""

    def find(self, code: str) -> TieredViewException | None: ...

    def save(self, item: TieredViewException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredViewException]: ...


@dataclass
class MemoryTieredViewExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredViewException]
    order: list[str]

    def find(self, code: str) -> TieredViewException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredViewException) -> None:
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

    def list(self) -> list[TieredViewException]:
        out: list[TieredViewException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_view_exception_store() -> TieredViewExceptionStore:
    return MemoryTieredViewExceptionStore(items={}, order=[])


@dataclass
class CachedTieredViewExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredViewExceptionStore
    entries: dict[str, TieredViewException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredViewException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredViewException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredViewException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredViewException]:
        return self.inner.list()


def new_cached_tiered_view_exception_store(
    inner: MemoryTieredViewExceptionStore,
    ttl: int,
    clock: Clock,
) -> TieredViewExceptionStore:
    return CachedTieredViewExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredViewExceptionQuery:
    """Selects tiered view exceptions. Empty fields match all."""

    owner_team: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredViewException) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredViewException]) -> list[TieredViewException]:
        matched: list[TieredViewException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_view_exceptions(
    store: TieredViewExceptionStore,
    query: TieredViewExceptionQuery,
) -> list[TieredViewException]:
    return query.apply(store.list())


class TieredViewExceptionAdjuster(Protocol):
    """One step of the tiered view exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredViewException, value: float) -> float: ...


@dataclass
class FlaggedTieredViewExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredViewException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTieredViewExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredViewException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredTieredViewExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredViewException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredViewExceptionEngine:
    """Runs the tiered view exception steps in order and keeps a trace of each."""

    steps: list[TieredViewExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredViewException) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[TieredViewException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_view_exception_engine(flags: Registry) -> TieredViewExceptionEngine:
    return TieredViewExceptionEngine(
        steps=[FlaggedTieredViewExceptionAdjuster(flags=flags, flag="tiered-view-exception-capped", percent=1.8), MinimumTieredViewExceptionAdjuster(minimum=33.6), TieredTieredViewExceptionAdjuster(bounds=[4185.0, 5023.0, 9806.0], rates=[0.83, 0.9, 1.11])],
        trace=[],
        floor=1.3,
        ceiling=84185.5,
    )


@dataclass
class TieredViewExceptionView:
    """How screens and exports show a tiered view exception."""

    code: str
    title_text: str
    description: str
    grace_days_text: str
    partition_text: str
    pinned_text: str
    active_text: str
    owner_team: str
    batch_size: str
    dataset_id_text: str
    minimum_text: str
    status_label: str


def to_tiered_view_exception_view(item: TieredViewException) -> TieredViewExceptionView:
    return TieredViewExceptionView(
        code=item.code,
        title_text=truncate(item.title, 80),
        description=item.description,
        grace_days_text=str(item.grace_days),
        partition_text=truncate(item.partition, 80),
        pinned_text=f"{item.pinned}",
        active_text=f"{item.active}",
        owner_team=item.owner_team,
        batch_size=str(item.batch_size),
        dataset_id_text=item.dataset_id,
        minimum_text=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_view_exception_views(items: list[TieredViewException]) -> list[TieredViewExceptionView]:
    views: list[TieredViewExceptionView] = []
    for item in items:
        views.append(to_tiered_view_exception_view(item))
    return views


def sum_tiered_view_exception_view(view: TieredViewExceptionView) -> float:
    parsed_grace_days = int(view.grace_days_text)
    parsed_batch_size = int(view.batch_size)
    parsed_minimum = float(view.minimum_text)
    return float(parsed_grace_days) + float(parsed_batch_size) + parsed_minimum


@dataclass
class TieredViewExceptionReport:
    """Totals of tiered view exceptions by owner team."""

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


def build_tiered_view_exception_report(
    title: str,
    items: list[TieredViewException],
    clock: Clock,
) -> TieredViewExceptionReport:
    groups: dict[str, list[TieredViewException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredViewException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return TieredViewExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredViewExceptionWorkflow:
    """Moves tiered view exceptions through their life cycle and keeps a journal of what it did."""

    store: TieredViewExceptionStore
    validator: TieredViewExceptionValidator
    clock: Clock
    journal: list[str]
    engine: TieredViewExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered view exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredViewExceptionStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered view exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredViewExceptionStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered view exception {code} not found")
        result = self.engine.price(item)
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


def new_tiered_view_exception_workflow(
    store: TieredViewExceptionStore,
    clock: Clock,
    flags: Registry,
) -> TieredViewExceptionWorkflow:
    return TieredViewExceptionWorkflow(
        store=store,
        validator=default_tiered_view_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_view_exception_engine(flags),
    )


def merge_tiered_view_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_view_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 32189.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 32189.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tiered_view_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
