"""Shadow milestones: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ShadowMilestoneStatus(StrEnum):
    """Where a shadow milestone is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ShadowMilestone:
    """The record of a shadow milestone and its current status."""

    code: str
    name: str
    amount: float
    updated_at: int
    external_ref: str
    status: ShadowMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowMilestoneStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ShadowMilestoneStatus) -> bool:
        match self.status:
            case ShadowMilestoneStatus.OPEN:
                match next_:
                    case ShadowMilestoneStatus.RESOLVED | ShadowMilestoneStatus.ARCHIVED:
                        return True
                return False
            case ShadowMilestoneStatus.IN_REVIEW:
                match next_:
                    case ShadowMilestoneStatus.REOPENED | ShadowMilestoneStatus.ARCHIVED:
                        return True
                return False
            case ShadowMilestoneStatus.RESOLVED:
                return next_ == ShadowMilestoneStatus.REOPENED or next_ == ShadowMilestoneStatus.ARCHIVED
            case ShadowMilestoneStatus.REOPENED:
                return next_ == ShadowMilestoneStatus.ARCHIVED
        return False

    def move_to(self, next_: ShadowMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'shadow milestone'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.updated_at) * self.amount, 2)

    def copy(self) -> ShadowMilestone:
        return ShadowMilestone(
            code=self.code,
            name=self.name,
            amount=self.amount,
            updated_at=self.updated_at,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_shadow_milestone(code: str, name: str) -> ShadowMilestone:
    """Starts a shadow milestone in status open."""
    return ShadowMilestone(
        code=code,
        name=name,
        amount=0.0,
        updated_at=0,
        external_ref="",
        status=ShadowMilestoneStatus.OPEN,
    )


class ShadowMilestoneRule(Protocol):
    """A rule a shadow milestone must pass. Check returns its problems, or none."""

    def check(self, item: ShadowMilestone) -> list[str]: ...


@dataclass
class ShadowMilestoneUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ShadowMilestone) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ShadowMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: ShadowMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowMilestoneRequiredExternalRefRule:
    message: str

    def check(self, item: ShadowMilestone) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: ShadowMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ShadowMilestoneNameLengthRule:
    max_length: int

    def check(self, item: ShadowMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowMilestoneAmountRangeRule:
    min: float
    max: float

    def check(self, item: ShadowMilestone) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ShadowMilestoneValidator:
    """Runs every rule of a shadow milestone."""

    rules: list[ShadowMilestoneRule]

    def validate(self, item: ShadowMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ShadowMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_milestone_validator() -> ShadowMilestoneValidator:
    return ShadowMilestoneValidator(
        rules=[ShadowMilestoneUpdatedAtRangeRule(min=64, max=3600), ShadowMilestoneCodeLengthRule(max_length=255), ShadowMilestoneRequiredExternalRefRule(message="shadow milestone needs a value"), ShadowMilestoneCodePrefixRule(prefix="ACM"), ShadowMilestoneNameLengthRule(max_length=1000), ShadowMilestoneAmountRangeRule(min=4.1, max=2106.9)],
    )


class ShadowMilestoneStore(Protocol):
    """Keeps shadow milestones by code."""

    def find(self, code: str) -> ShadowMilestone | None: ...

    def save(self, item: ShadowMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowMilestone]: ...


@dataclass
class MemoryShadowMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowMilestone]
    order: list[str]

    def find(self, code: str) -> ShadowMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowMilestone) -> None:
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

    def list(self) -> list[ShadowMilestone]:
        out: list[ShadowMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_milestone_store() -> ShadowMilestoneStore:
    return MemoryShadowMilestoneStore(items={}, order=[])


@dataclass
class CachedShadowMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowMilestoneStore
    entries: dict[str, ShadowMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowMilestone]:
        return self.inner.list()


def new_cached_shadow_milestone_store(
    inner: MemoryShadowMilestoneStore,
    ttl: int,
    clock: Clock,
) -> ShadowMilestoneStore:
    return CachedShadowMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowMilestoneQuery:
    """Selects shadow milestones. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowMilestone) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowMilestone]) -> list[ShadowMilestone]:
        matched: list[ShadowMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_milestones(store: ShadowMilestoneStore, query: ShadowMilestoneQuery) -> list[ShadowMilestone]:
    return query.apply(store.list())


class ShadowMilestoneAdjuster(Protocol):
    """One step of the shadow milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowMilestone, value: float) -> float: ...


@dataclass
class TieredShadowMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ShadowMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameShadowMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ShadowMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedShadowMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ShadowMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ShadowMilestoneEngine:
    """Runs the shadow milestone steps in order and keeps a trace of each."""

    steps: list[ShadowMilestoneAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ShadowMilestone) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[ShadowMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_shadow_milestone_engine(flags: Registry) -> ShadowMilestoneEngine:
    return ShadowMilestoneEngine(
        steps=[TieredShadowMilestoneAdjuster(bounds=[4643.0, 4807.0, 4837.0], rates=[0.81, 0.88, 0.92]), NameShadowMilestoneAdjuster(factors={"east": 0.97, "online": 1.27, "south": 1.37}), FlaggedShadowMilestoneAdjuster(flags=flags, flag="shadow-milestone-tiered", percent=2.0)],
        trace=[],
        floor=1.7,
        ceiling=11493.9,
    )


@dataclass
class ShadowMilestoneView:
    """How screens and exports show a shadow milestone."""

    code_text: str
    name_text: str
    amount: str
    updated_at_text: str
    external_ref: str
    status_label: str


def to_shadow_milestone_view(item: ShadowMilestone) -> ShadowMilestoneView:
    return ShadowMilestoneView(
        code_text=item.code,
        name_text=truncate(item.name, 120),
        amount=format(item.amount, ".2f"),
        updated_at_text=str(item.updated_at),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_shadow_milestone_views(items: list[ShadowMilestone]) -> list[ShadowMilestoneView]:
    views: list[ShadowMilestoneView] = []
    for item in items:
        views.append(to_shadow_milestone_view(item))
    return views


def sum_shadow_milestone_view(view: ShadowMilestoneView) -> float:
    parsed_amount = float(view.amount)
    parsed_updated_at = int(view.updated_at_text)
    return parsed_amount + float(parsed_updated_at)


@dataclass
class ShadowMilestoneReport:
    """Totals of shadow milestones by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_shadow_milestone_report(title: str, items: list[ShadowMilestone], clock: Clock) -> ShadowMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ShadowMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_shadow_milestone_code(code: str) -> str:
    """Puts a shadow milestone code in its canonical SM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SM-"):
        return clean
    return f"SM-{clean.replace(' ', '-')}"


def shadow_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def merge_shadow_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
