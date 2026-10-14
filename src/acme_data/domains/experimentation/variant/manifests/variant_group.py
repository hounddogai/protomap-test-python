"""Variant groups: the record, its validation rules, stores, calculation, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class VariantGroupStatus(StrEnum):
    """Where a variant group is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class VariantGroup:
    """One variant group, with what the planners need to act on it."""

    code: str
    name: str
    column: str
    visible: bool
    description: str
    freshness_hours: int
    amount: float
    channel: str
    minimum: float
    status: VariantGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantGroupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: VariantGroupStatus) -> bool:
        match self.status:
            case VariantGroupStatus.OPEN:
                return next_ == VariantGroupStatus.RESOLVED or next_ == VariantGroupStatus.ARCHIVED
            case VariantGroupStatus.IN_REVIEW:
                match next_:
                    case VariantGroupStatus.RESOLVED | VariantGroupStatus.REOPENED:
                        return True
                return False
            case VariantGroupStatus.RESOLVED:
                match next_:
                    case VariantGroupStatus.ARCHIVED:
                        return True
                return False
            case VariantGroupStatus.REOPENED:
                return next_ == VariantGroupStatus.ARCHIVED
        return False

    def move_to(self, next_: VariantGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_total(self) -> float:
        return round(self.amount * float(self.freshness_hours), 2)

    def copy(self) -> VariantGroup:
        return VariantGroup(
            code=self.code,
            name=self.name,
            column=self.column,
            visible=self.visible,
            description=self.description,
            freshness_hours=self.freshness_hours,
            amount=self.amount,
            channel=self.channel,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_variant_group(code: str, name: str) -> VariantGroup:
    """Starts a variant group in status open."""
    return VariantGroup(
        code=code,
        name=name,
        column="",
        visible=False,
        description="",
        freshness_hours=0,
        amount=0.0,
        channel="",
        minimum=0.0,
        status=VariantGroupStatus.OPEN,
    )


class VariantGroupRule(Protocol):
    """A rule a variant group must pass. Check returns its problems, or none."""

    def check(self, item: VariantGroup) -> list[str]: ...


@dataclass
class VariantGroupRequiredCodeRule:
    message: str

    def check(self, item: VariantGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantGroupVisibleGuardRule:
    limit: int

    def check(self, item: VariantGroup) -> list[str]:
        if item.visible and item.freshness_hours > self.limit:
            return [f"freshness hours {item.freshness_hours} exceeds {self.limit} while visible"]
        return []


@dataclass
class VariantGroupDescriptionLengthRule:
    max_length: int

    def check(self, item: VariantGroup) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantGroupValidator:
    """Runs every rule of a variant group."""

    rules: list[VariantGroupRule]

    def validate(self, item: VariantGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: VariantGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_group_validator() -> VariantGroupValidator:
    return VariantGroupValidator(
        rules=[VariantGroupRequiredCodeRule(message="variant group needs an entry"), VariantGroupVisibleGuardRule(limit=64), VariantGroupDescriptionLengthRule(max_length=1000)],
    )


class VariantGroupStore(Protocol):
    """Keeps variant groups by code."""

    def find(self, code: str) -> VariantGroup | None: ...

    def save(self, item: VariantGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantGroup]: ...


@dataclass
class MemoryVariantGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantGroup]
    order: list[str]

    def find(self, code: str) -> VariantGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantGroup) -> None:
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

    def list(self) -> list[VariantGroup]:
        out: list[VariantGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_group_store() -> VariantGroupStore:
    return MemoryVariantGroupStore(items={}, order=[])


@dataclass
class CachedVariantGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantGroupStore
    entries: dict[str, VariantGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantGroup]:
        return self.inner.list()


def new_cached_variant_group_store(inner: MemoryVariantGroupStore, ttl: int, clock: Clock) -> VariantGroupStore:
    return CachedVariantGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantGroupQuery:
    """Selects variant groups. Empty fields match all."""

    channel: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: VariantGroup) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantGroup]) -> list[VariantGroup]:
        matched: list[VariantGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_groups(store: VariantGroupStore, query: VariantGroupQuery) -> list[VariantGroup]:
    return query.apply(store.list())


class VariantGroupAdjuster(Protocol):
    """One step of the variant group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantGroup, value: float) -> float: ...


@dataclass
class TieredVariantGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: VariantGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChannelVariantGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: VariantGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapVariantGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: VariantGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class VariantGroupEngine:
    """Runs the variant group steps in order and keeps a trace of each."""

    steps: list[VariantGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: VariantGroup) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[VariantGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_variant_group_engine() -> VariantGroupEngine:
    return VariantGroupEngine(
        steps=[TieredVariantGroupAdjuster(bounds=[1489.0, 7510.0, 9167.0], rates=[1.03, 0.98, 1.08]), ChannelVariantGroupAdjuster(factors={"central": 0.91, "west": 1.35}), CapVariantGroupAdjuster(cap=45240.0)],
        trace=[],
        floor=3.7,
        ceiling=60059.5,
    )


@dataclass
class VariantGroupView:
    """How screens and exports show a variant group."""

    code: str
    name: str
    column: str
    visible: str
    description: str
    freshness_hours: str
    amount: str
    channel_text: str
    minimum: str
    status_label: str


def to_variant_group_view(item: VariantGroup) -> VariantGroupView:
    return VariantGroupView(
        code=truncate(item.code, 120),
        name=item.name,
        column=item.column,
        visible=f"{item.visible}",
        description=item.description,
        freshness_hours=str(item.freshness_hours),
        amount=format(item.amount, ".2f"),
        channel_text=item.channel,
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_variant_group_views(items: list[VariantGroup]) -> list[VariantGroupView]:
    views: list[VariantGroupView] = []
    for item in items:
        views.append(to_variant_group_view(item))
    return views


def sum_variant_group_view(view: VariantGroupView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_amount = float(view.amount)
    parsed_minimum = float(view.minimum)
    return float(parsed_freshness_hours) + parsed_amount + parsed_minimum


@dataclass
class VariantGroupReport:
    """Totals of variant groups by channel."""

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


def build_variant_group_report(title: str, items: list[VariantGroup], clock: Clock) -> VariantGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return VariantGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class VariantGroupDesk:
    """Moves variant groups through their life cycle and keeps a journal of what it did."""

    store: VariantGroupStore
    validator: VariantGroupValidator
    clock: Clock
    journal: list[str]
    engine: VariantGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant group {code} not found")
        self.validator.require_valid(item)
        item.move_to(VariantGroupStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(VariantGroupStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant group {code} not found")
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


def new_variant_group_desk(store: VariantGroupStore, clock: Clock) -> VariantGroupDesk:
    return VariantGroupDesk(
        store=store,
        validator=default_variant_group_validator(),
        clock=clock,
        journal=[],
        engine=default_variant_group_engine(),
    )


def variant_group_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def variant_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93021.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93021.0:
            break
        spent += amount
        accepted += 1
    return accepted


def variant_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
