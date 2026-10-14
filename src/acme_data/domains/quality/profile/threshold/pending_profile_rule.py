"""Pending profile rules: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingProfileRuleStatus(StrEnum):
    """Where a pending profile rule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingProfileRule:
    """The record of a pending profile rule and its current status."""

    code: str
    name: str
    source: str
    approved: bool
    floor_value: float
    pinned: bool
    title: str
    status: PendingProfileRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingProfileRuleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingProfileRuleStatus) -> bool:
        match self.status:
            case PendingProfileRuleStatus.NEW:
                return next_ == PendingProfileRuleStatus.FAILED
            case PendingProfileRuleStatus.QUEUED:
                match next_:
                    case PendingProfileRuleStatus.DONE:
                        return True
                return False
            case PendingProfileRuleStatus.RUNNING:
                return next_ == PendingProfileRuleStatus.DONE or next_ == PendingProfileRuleStatus.FAILED
            case PendingProfileRuleStatus.DONE:
                match next_:
                    case PendingProfileRuleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingProfileRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending profile rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return self.floor_value

    def copy(self) -> PendingProfileRule:
        return PendingProfileRule(
            code=self.code,
            name=self.name,
            source=self.source,
            approved=self.approved,
            floor_value=self.floor_value,
            pinned=self.pinned,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_pending_profile_rule(code: str, name: str) -> PendingProfileRule:
    """Starts a pending profile rule in status new."""
    return PendingProfileRule(
        code=code,
        name=name,
        source="",
        approved=False,
        floor_value=0.0,
        pinned=False,
        title="",
        status=PendingProfileRuleStatus.NEW,
    )


class PendingProfileRuleRule(Protocol):
    """A rule a pending profile rule must pass. Check returns its problems, or none."""

    def check(self, item: PendingProfileRule) -> list[str]: ...


@dataclass
class PendingProfileRuleFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: PendingProfileRule) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class PendingProfileRuleSourceLengthRule:
    max_length: int

    def check(self, item: PendingProfileRule) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingProfileRuleApprovedGuardRule:
    limit: float

    def check(self, item: PendingProfileRule) -> list[str]:
        if item.approved and item.floor_value > self.limit:
            return [f"floor value {item.floor_value} exceeds {self.limit} while approved"]
        return []


@dataclass
class PendingProfileRuleCodePrefixRule:
    prefix: str

    def check(self, item: PendingProfileRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingProfileRuleRequiredNameRule:
    message: str

    def check(self, item: PendingProfileRule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingProfileRuleValidator:
    """Runs every rule of a pending profile rule."""

    rules: list[PendingProfileRuleRule]

    def validate(self, item: PendingProfileRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingProfileRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingProfileRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_profile_rule_validator() -> PendingProfileRuleValidator:
    return PendingProfileRuleValidator(
        rules=[PendingProfileRuleFloorValueRangeRule(min=0.4, max=541.3), PendingProfileRuleSourceLengthRule(max_length=3600), PendingProfileRuleApprovedGuardRule(limit=7.4), PendingProfileRuleCodePrefixRule(prefix="Q"), PendingProfileRuleRequiredNameRule(message="pending profile rule needs this field")],
    )


class PendingProfileRuleStore(Protocol):
    """Keeps pending profile rules by code."""

    def find(self, code: str) -> PendingProfileRule | None: ...

    def save(self, item: PendingProfileRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingProfileRule]: ...


@dataclass
class MemoryPendingProfileRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingProfileRule]
    order: list[str]

    def find(self, code: str) -> PendingProfileRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingProfileRule) -> None:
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

    def list(self) -> list[PendingProfileRule]:
        out: list[PendingProfileRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_profile_rule_store() -> PendingProfileRuleStore:
    return MemoryPendingProfileRuleStore(items={}, order=[])


@dataclass
class CachedPendingProfileRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingProfileRuleStore
    entries: dict[str, PendingProfileRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingProfileRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingProfileRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingProfileRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingProfileRule]:
        return self.inner.list()


def new_cached_pending_profile_rule_store(
    inner: MemoryPendingProfileRuleStore,
    ttl: int,
    clock: Clock,
) -> PendingProfileRuleStore:
    return CachedPendingProfileRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingProfileRuleQuery:
    """Selects pending profile rules. Empty fields match all."""

    source: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingProfileRule) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingProfileRule]) -> list[PendingProfileRule]:
        matched: list[PendingProfileRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_profile_rules(
    store: PendingProfileRuleStore,
    query: PendingProfileRuleQuery,
) -> list[PendingProfileRule]:
    return query.apply(store.list())


class PendingProfileRuleAdjuster(Protocol):
    """One step of the pending profile rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingProfileRule, value: float) -> float: ...


@dataclass
class TieredPendingProfileRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingProfileRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumPendingProfileRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingProfileRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapPendingProfileRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingProfileRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingProfileRuleEngine:
    """Runs the pending profile rule steps in order and keeps a trace of each."""

    steps: list[PendingProfileRuleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingProfileRule) -> float:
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

    def evaluate_all(self, items: list[PendingProfileRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_profile_rule_engine() -> PendingProfileRuleEngine:
    return PendingProfileRuleEngine(
        steps=[TieredPendingProfileRuleAdjuster(bounds=[7043.0, 7167.0], rates=[1.17, 0.81]), MinimumPendingProfileRuleAdjuster(minimum=2.2), CapPendingProfileRuleAdjuster(cap=2886.0)],
        trace=[],
        floor=0.8,
        ceiling=46376.9,
    )


@dataclass
class PendingProfileRuleView:
    """How screens and exports show a pending profile rule."""

    code: str
    name: str
    source_text: str
    approved: str
    floor_value: str
    pinned_text: str
    title_text: str
    status_label: str


def to_pending_profile_rule_view(item: PendingProfileRule) -> PendingProfileRuleView:
    return PendingProfileRuleView(
        code=item.code,
        name=item.name,
        source_text=item.source,
        approved=f"{item.approved}",
        floor_value=format(item.floor_value, ".2f"),
        pinned_text=f"{item.pinned}",
        title_text=truncate(item.title, 64),
        status_label=f"{item.status}".upper(),
    )


def to_pending_profile_rule_views(items: list[PendingProfileRule]) -> list[PendingProfileRuleView]:
    views: list[PendingProfileRuleView] = []
    for item in items:
        views.append(to_pending_profile_rule_view(item))
    return views


def sum_pending_profile_rule_view(view: PendingProfileRuleView) -> float:
    parsed_floor_value = float(view.floor_value)
    return parsed_floor_value


@dataclass
class PendingProfileRuleReport:
    """Totals of pending profile rules by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_pending_profile_rule_report(
    title: str,
    items: list[PendingProfileRule],
    clock: Clock,
) -> PendingProfileRuleReport:
    groups: dict[str, list[PendingProfileRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingProfileRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PendingProfileRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_profile_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_pending_profile_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
