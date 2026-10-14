"""View thresholds: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ViewThresholdStatus(StrEnum):
    """Where a view threshold is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ViewThreshold:
    """The record of a view threshold and its current status."""

    code: str
    title: str
    approved: bool
    contact_email: str
    floor_value: float
    external_ref: str
    country: str
    revision: int
    status: ViewThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewThresholdStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ViewThresholdStatus) -> bool:
        match self.status:
            case ViewThresholdStatus.PLANNED:
                return next_ == ViewThresholdStatus.IN_PROGRESS
            case ViewThresholdStatus.SCHEDULED:
                match next_:
                    case ViewThresholdStatus.IN_PROGRESS | ViewThresholdStatus.COMPLETED:
                        return True
                return False
            case ViewThresholdStatus.IN_PROGRESS:
                return next_ == ViewThresholdStatus.CANCELLED
            case ViewThresholdStatus.COMPLETED:
                match next_:
                    case ViewThresholdStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ViewThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_volume(self) -> float:
        return round(self.floor_value + float(self.revision), 2)

    def copy(self) -> ViewThreshold:
        return ViewThreshold(
            code=self.code,
            title=self.title,
            approved=self.approved,
            contact_email=self.contact_email,
            floor_value=self.floor_value,
            external_ref=self.external_ref,
            country=self.country,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_view_threshold(code: str, title: str) -> ViewThreshold:
    """Starts a view threshold in status planned."""
    return ViewThreshold(
        code=code,
        title=title,
        approved=False,
        contact_email="",
        floor_value=0.0,
        external_ref="",
        country="",
        revision=0,
        status=ViewThresholdStatus.PLANNED,
    )


class ViewThresholdRule(Protocol):
    """A rule a view threshold must pass. Check returns its problems, or none."""

    def check(self, item: ViewThreshold) -> list[str]: ...


@dataclass
class ViewThresholdRequiredExternalRefRule:
    message: str

    def check(self, item: ViewThreshold) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewThresholdCodePrefixRule:
    prefix: str

    def check(self, item: ViewThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ViewThresholdTitleLengthRule:
    max_length: int

    def check(self, item: ViewThreshold) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewThresholdRequiredContactEmailRule:
    message: str

    def check(self, item: ViewThreshold) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewThresholdCodeLengthRule:
    max_length: int

    def check(self, item: ViewThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewThresholdRequiredTitleRule:
    message: str

    def check(self, item: ViewThreshold) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewThresholdValidator:
    """Runs every rule of a view threshold."""

    rules: list[ViewThresholdRule]

    def validate(self, item: ViewThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ViewThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_threshold_validator() -> ViewThresholdValidator:
    return ViewThresholdValidator(
        rules=[ViewThresholdRequiredExternalRefRule(message="view threshold needs this field"), ViewThresholdCodePrefixRule(prefix="X"), ViewThresholdTitleLengthRule(max_length=3600), ViewThresholdRequiredContactEmailRule(message="view threshold needs a value"), ViewThresholdCodeLengthRule(max_length=120), ViewThresholdRequiredTitleRule(message="view threshold needs a value")],
    )


class ViewThresholdStore(Protocol):
    """Keeps view thresholds by code."""

    def find(self, code: str) -> ViewThreshold | None: ...

    def save(self, item: ViewThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewThreshold]: ...


@dataclass
class MemoryViewThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewThreshold]
    order: list[str]

    def find(self, code: str) -> ViewThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewThreshold) -> None:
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

    def list(self) -> list[ViewThreshold]:
        out: list[ViewThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_threshold_store() -> ViewThresholdStore:
    return MemoryViewThresholdStore(items={}, order=[])


@dataclass
class CachedViewThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewThresholdStore
    entries: dict[str, ViewThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewThreshold]:
        return self.inner.list()


def new_cached_view_threshold_store(inner: MemoryViewThresholdStore, ttl: int, clock: Clock) -> ViewThresholdStore:
    return CachedViewThresholdStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewThresholdQuery:
    """Selects view thresholds. Empty fields match all."""

    country: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: ViewThreshold) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewThreshold]) -> list[ViewThreshold]:
        matched: list[ViewThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_thresholds(store: ViewThresholdStore, query: ViewThresholdQuery) -> list[ViewThreshold]:
    return query.apply(store.list())


class ViewThresholdAdjuster(Protocol):
    """One step of the view threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewThreshold, value: float) -> float: ...


@dataclass
class TieredViewThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ViewThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingViewThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ViewThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedViewThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ViewThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryViewThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ViewThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ViewThresholdFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: ViewThreshold, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class MinimumViewThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ViewThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ViewThresholdEngine:
    """Runs the view threshold steps in order and keeps a trace of each."""

    steps: list[ViewThresholdAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ViewThreshold) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[ViewThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_view_threshold_engine(flags: Registry) -> ViewThresholdEngine:
    return ViewThresholdEngine(
        steps=[TieredViewThresholdAdjuster(bounds=[3303.0, 6164.0, 7649.0], rates=[0.92, 0.87, 1.1]), RoundingViewThresholdAdjuster(step=0.25), FlaggedViewThresholdAdjuster(flags=flags, flag="view-threshold-rolling", percent=7.1), CountryViewThresholdAdjuster(factors={"east": 1.22, "central": 1.21}), ViewThresholdFloorValueOffsetAdjuster(weight=1.8), MinimumViewThresholdAdjuster(minimum=13.7)],
        trace=[],
        floor=4.5,
        ceiling=46657.0,
    )


@dataclass
class ViewThresholdView:
    """How screens and exports show a view threshold."""

    code_text: str
    title: str
    approved: str
    contact_email: str
    floor_value: str
    external_ref: str
    country_text: str
    revision: str
    status_label: str


def to_view_threshold_view(item: ViewThreshold) -> ViewThresholdView:
    return ViewThresholdView(
        code_text=truncate(item.code, 40),
        title=truncate(item.title, 80),
        approved=f"{item.approved}",
        contact_email=item.contact_email,
        floor_value=format(item.floor_value, ".2f"),
        external_ref=truncate(item.external_ref, 64),
        country_text=item.country,
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_view_threshold_views(items: list[ViewThreshold]) -> list[ViewThresholdView]:
    views: list[ViewThresholdView] = []
    for item in items:
        views.append(to_view_threshold_view(item))
    return views


def sum_view_threshold_view(view: ViewThresholdView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_revision = int(view.revision)
    return parsed_floor_value + float(parsed_revision)


@dataclass
class ViewThresholdReport:
    """Totals of view thresholds by country."""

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


def build_view_threshold_report(title: str, items: list[ViewThreshold], clock: Clock) -> ViewThresholdReport:
    groups: dict[str, list[ViewThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ViewThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return ViewThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ViewThresholdService:
    """Moves view thresholds through their life cycle and keeps a journal of what it did."""

    store: ViewThresholdStore
    validator: ViewThresholdValidator
    clock: Clock
    journal: list[str]
    engine: ViewThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(ViewThresholdStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ViewThresholdStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view threshold {code} not found")
        result = self.engine.run(item)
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


def new_view_threshold_service(store: ViewThresholdStore, clock: Clock, flags: Registry) -> ViewThresholdService:
    return ViewThresholdService(
        store=store,
        validator=default_view_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_view_threshold_engine(flags),
    )


def view_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1717.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1717.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_view_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("view-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_view_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def view_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.55
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
