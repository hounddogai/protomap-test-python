"""Steward groups: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StewardGroupStatus(StrEnum):
    """Where a steward group is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StewardGroup:
    """One steward group, with what the planners need to act on it."""

    code: str
    label: str
    revision: int
    null_ratio: float
    attributes: dict[str, str]
    name: str
    budget: float
    tags: list[str]
    category: str
    owner_team: str
    archived: bool
    status: StewardGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardGroupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StewardGroupStatus) -> bool:
        match self.status:
            case StewardGroupStatus.OPEN:
                return next_ == StewardGroupStatus.REOPENED
            case StewardGroupStatus.IN_REVIEW:
                return next_ == StewardGroupStatus.RESOLVED
            case StewardGroupStatus.RESOLVED:
                match next_:
                    case StewardGroupStatus.REOPENED | StewardGroupStatus.ARCHIVED:
                        return True
                return False
            case StewardGroupStatus.REOPENED:
                match next_:
                    case StewardGroupStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: StewardGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_total(self) -> float:
        return round(self.budget * self.null_ratio, 2)

    def copy(self) -> StewardGroup:
        return StewardGroup(
            code=self.code,
            label=self.label,
            revision=self.revision,
            null_ratio=self.null_ratio,
            attributes=self.attributes,
            name=self.name,
            budget=self.budget,
            tags=self.tags,
            category=self.category,
            owner_team=self.owner_team,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_steward_group(code: str, label: str) -> StewardGroup:
    """Starts a steward group in status open."""
    return StewardGroup(
        code=code,
        label=label,
        revision=0,
        null_ratio=0.0,
        attributes={},
        name="",
        budget=0.0,
        tags=[],
        category="",
        owner_team="",
        archived=False,
        status=StewardGroupStatus.OPEN,
    )


class StewardGroupRule(Protocol):
    """A rule a steward group must pass. Check returns its problems, or none."""

    def check(self, item: StewardGroup) -> list[str]: ...


@dataclass
class StewardGroupRequiredCategoryRule:
    message: str

    def check(self, item: StewardGroup) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardGroupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StewardGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class StewardGroupRequiredCodeRule:
    message: str

    def check(self, item: StewardGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardGroupNameLengthRule:
    max_length: int

    def check(self, item: StewardGroup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardGroupBudgetRangeRule:
    min: float
    max: float

    def check(self, item: StewardGroup) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StewardGroupCodeLengthRule:
    max_length: int

    def check(self, item: StewardGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardGroupValidator:
    """Runs every rule of a steward group."""

    rules: list[StewardGroupRule]

    def validate(self, item: StewardGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StewardGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_group_validator() -> StewardGroupValidator:
    return StewardGroupValidator(
        rules=[StewardGroupRequiredCategoryRule(message="steward group needs an entry"), StewardGroupAllowedCodeRule(allowed=["tiered", "pending"]), StewardGroupRequiredCodeRule(message="steward group needs this field"), StewardGroupNameLengthRule(max_length=86400), StewardGroupBudgetRangeRule(min=1.7, max=3948.2), StewardGroupCodeLengthRule(max_length=120)],
    )


class StewardGroupStore(Protocol):
    """Keeps steward groups by code."""

    def find(self, code: str) -> StewardGroup | None: ...

    def save(self, item: StewardGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardGroup]: ...


@dataclass
class MemoryStewardGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardGroup]
    order: list[str]

    def find(self, code: str) -> StewardGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardGroup) -> None:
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

    def list(self) -> list[StewardGroup]:
        out: list[StewardGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_group_store() -> StewardGroupStore:
    return MemoryStewardGroupStore(items={}, order=[])


@dataclass
class CachedStewardGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardGroupStore
    entries: dict[str, StewardGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardGroup]:
        return self.inner.list()


def new_cached_steward_group_store(inner: MemoryStewardGroupStore, ttl: int, clock: Clock) -> StewardGroupStore:
    return CachedStewardGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardGroupQuery:
    """Selects steward groups. Empty fields match all."""

    category: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: StewardGroup) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardGroup]) -> list[StewardGroup]:
        matched: list[StewardGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_groups(store: StewardGroupStore, query: StewardGroupQuery) -> list[StewardGroup]:
    return query.apply(store.list())


class StewardGroupAdjuster(Protocol):
    """One step of the steward group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardGroup, value: float) -> float: ...


@dataclass
class CategoryStewardGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: StewardGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedStewardGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StewardGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StewardGroupRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: StewardGroup, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class PercentStewardGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StewardGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStewardGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StewardGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingStewardGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StewardGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StewardGroupEngine:
    """Runs the steward group steps in order and keeps a trace of each."""

    steps: list[StewardGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StewardGroup) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StewardGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_steward_group_engine(flags: Registry) -> StewardGroupEngine:
    return StewardGroupEngine(
        steps=[CategoryStewardGroupAdjuster(factors={"online": 1.26}), FlaggedStewardGroupAdjuster(flags=flags, flag="steward-group-rolling", percent=6.3), StewardGroupRevisionOffsetAdjuster(weight=1.26), PercentStewardGroupAdjuster(percent=24.4), TieredStewardGroupAdjuster(bounds=[937.0, 1138.0, 3683.0, 4412.0], rates=[1.06, 1.2, 0.92, 0.97]), RoundingStewardGroupAdjuster(step=1.0)],
        trace=[],
        floor=1.0,
        ceiling=27464.0,
    )


@dataclass
class StewardGroupReport:
    """Totals of steward groups by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_steward_group_report(title: str, items: list[StewardGroup], clock: Clock) -> StewardGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return StewardGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StewardGroupService:
    """Moves steward groups through their life cycle and keeps a journal of what it did."""

    store: StewardGroupStore
    validator: StewardGroupValidator
    clock: Clock
    journal: list[str]
    engine: StewardGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward group {code} not found")
        self.validator.require_valid(item)
        item.move_to(StewardGroupStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StewardGroupStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward group {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_steward_group_service(store: StewardGroupStore, clock: Clock, flags: Registry) -> StewardGroupService:
    return StewardGroupService(
        store=store,
        validator=default_steward_group_validator(),
        clock=clock,
        journal=[],
        engine=default_steward_group_engine(flags),
    )


def steward_group_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_steward_group(score: float) -> str:
    """Names the band a steward group score falls in."""
    if score < 22.3:
        return "medium"
    if score < 34.4:
        return "high"
    if score < 46.9:
        return "critical"
    return "low"
