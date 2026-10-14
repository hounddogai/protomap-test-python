"""Throttle targets: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ThrottleTargetStatus(StrEnum):
    """Where a throttle target is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ThrottleTarget:
    """The record of a throttle target and its current status."""

    code: str
    name: str
    floor_value: float
    model_id: str
    unit: str
    window_days: int
    country: str
    revision: int
    status: ThrottleTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleTargetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ThrottleTargetStatus) -> bool:
        match self.status:
            case ThrottleTargetStatus.OPEN:
                match next_:
                    case ThrottleTargetStatus.RESOLVED:
                        return True
                return False
            case ThrottleTargetStatus.IN_REVIEW:
                match next_:
                    case ThrottleTargetStatus.REOPENED:
                        return True
                return False
            case ThrottleTargetStatus.RESOLVED:
                match next_:
                    case ThrottleTargetStatus.REOPENED:
                        return True
                return False
            case ThrottleTargetStatus.REOPENED:
                return next_ == ThrottleTargetStatus.ARCHIVED
        return False

    def move_to(self, next_: ThrottleTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_volume(self) -> float:
        return round(float(self.window_days) + float(self.revision), 2)

    def copy(self) -> ThrottleTarget:
        return ThrottleTarget(
            code=self.code,
            name=self.name,
            floor_value=self.floor_value,
            model_id=self.model_id,
            unit=self.unit,
            window_days=self.window_days,
            country=self.country,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_throttle_target(code: str, name: str) -> ThrottleTarget:
    """Starts a throttle target in status open."""
    return ThrottleTarget(
        code=code,
        name=name,
        floor_value=0.0,
        model_id="",
        unit="",
        window_days=0,
        country="",
        revision=0,
        status=ThrottleTargetStatus.OPEN,
    )


class ThrottleTargetRule(Protocol):
    """A rule a throttle target must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleTarget) -> list[str]: ...


@dataclass
class ThrottleTargetUnitLengthRule:
    max_length: int

    def check(self, item: ThrottleTarget) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleTargetRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ThrottleTarget) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ThrottleTargetNameLengthRule:
    max_length: int

    def check(self, item: ThrottleTarget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleTargetAllowedCountryRule:
    allowed: list[str]

    def check(self, item: ThrottleTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is blocked"]
        return []


@dataclass
class ThrottleTargetRequiredNameRule:
    message: str

    def check(self, item: ThrottleTarget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleTargetValidator:
    """Runs every rule of a throttle target."""

    rules: list[ThrottleTargetRule]

    def validate(self, item: ThrottleTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ThrottleTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_target_validator() -> ThrottleTargetValidator:
    return ThrottleTargetValidator(
        rules=[ThrottleTargetUnitLengthRule(max_length=80), ThrottleTargetRevisionRangeRule(min=64, max=255), ThrottleTargetNameLengthRule(max_length=80), ThrottleTargetAllowedCountryRule(allowed=["tiered", "primary"]), ThrottleTargetRequiredNameRule(message="throttle target needs a value")],
    )


class ThrottleTargetStore(Protocol):
    """Keeps throttle targets by code."""

    def find(self, code: str) -> ThrottleTarget | None: ...

    def save(self, item: ThrottleTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleTarget]: ...


@dataclass
class MemoryThrottleTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleTarget]
    order: list[str]

    def find(self, code: str) -> ThrottleTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleTarget) -> None:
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

    def list(self) -> list[ThrottleTarget]:
        out: list[ThrottleTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_target_store() -> ThrottleTargetStore:
    return MemoryThrottleTargetStore(items={}, order=[])


@dataclass
class CachedThrottleTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleTargetStore
    entries: dict[str, ThrottleTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleTarget]:
        return self.inner.list()


def new_cached_throttle_target_store(
    inner: MemoryThrottleTargetStore,
    ttl: int,
    clock: Clock,
) -> ThrottleTargetStore:
    return CachedThrottleTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleTargetQuery:
    """Selects throttle targets. Empty fields match all."""

    unit: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleTarget) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleTarget]) -> list[ThrottleTarget]:
        matched: list[ThrottleTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_targets(store: ThrottleTargetStore, query: ThrottleTargetQuery) -> list[ThrottleTarget]:
    return query.apply(store.list())


@dataclass
class ThrottleTargetView:
    """How screens and exports show a throttle target."""

    code: str
    name: str
    floor_value_text: str
    model_id: str
    unit: str
    window_days: str
    country: str
    revision_text: str
    status_label: str


def to_throttle_target_view(item: ThrottleTarget) -> ThrottleTargetView:
    return ThrottleTargetView(
        code=item.code,
        name=truncate(item.name, 40),
        floor_value_text=format(item.floor_value, ".2f"),
        model_id=item.model_id,
        unit=item.unit,
        window_days=str(item.window_days),
        country=item.country,
        revision_text=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_throttle_target_views(items: list[ThrottleTarget]) -> list[ThrottleTargetView]:
    views: list[ThrottleTargetView] = []
    for item in items:
        views.append(to_throttle_target_view(item))
    return views


def sum_throttle_target_view(view: ThrottleTargetView) -> float:
    parsed_floor_value = float(view.floor_value_text)
    parsed_window_days = int(view.window_days)
    parsed_revision = int(view.revision_text)
    return parsed_floor_value + float(parsed_window_days) + float(parsed_revision)


@dataclass
class ThrottleTargetReport:
    """Totals of throttle targets by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_throttle_target_report(title: str, items: list[ThrottleTarget], clock: Clock) -> ThrottleTargetReport:
    groups: dict[str, list[ThrottleTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ThrottleTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return ThrottleTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ThrottleTargetService:
    """Moves throttle targets through their life cycle and keeps a journal of what it did."""

    store: ThrottleTargetStore
    validator: ThrottleTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle target {code} not found")
        self.validator.require_valid(item)
        item.move_to(ThrottleTargetStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ThrottleTargetStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_throttle_target_service(store: ThrottleTargetStore, clock: Clock) -> ThrottleTargetService:
    return ThrottleTargetService(
        store=store,
        validator=default_throttle_target_validator(),
        clock=clock,
        journal=[],
    )


def merge_throttle_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def throttle_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def probe_throttle_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("throttle-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
