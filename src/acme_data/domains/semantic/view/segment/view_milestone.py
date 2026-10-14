"""View milestones: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.score.dimension_mapping import (
    DimensionMapping,
    normalize_dimension_mapping_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ViewMilestoneStatus(StrEnum):
    """Where a view milestone is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ViewMilestone:
    """A view milestone as the view team keeps it."""

    code: str
    name: str
    currency: str
    contact_email: str
    ratio: float
    amount: float
    limit: int
    country: str
    notes: str
    revision: int
    status: ViewMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewMilestoneStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ViewMilestoneStatus) -> bool:
        match self.status:
            case ViewMilestoneStatus.OPEN:
                match next_:
                    case ViewMilestoneStatus.RESOLVED | ViewMilestoneStatus.REOPENED:
                        return True
                return False
            case ViewMilestoneStatus.IN_REVIEW:
                match next_:
                    case ViewMilestoneStatus.REOPENED:
                        return True
                return False
            case ViewMilestoneStatus.RESOLVED:
                match next_:
                    case ViewMilestoneStatus.REOPENED:
                        return True
                return False
            case ViewMilestoneStatus.REOPENED:
                match next_:
                    case ViewMilestoneStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ViewMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_load(self) -> float:
        return round(self.ratio - self.amount, 2)

    def copy(self) -> ViewMilestone:
        return ViewMilestone(
            code=self.code,
            name=self.name,
            currency=self.currency,
            contact_email=self.contact_email,
            ratio=self.ratio,
            amount=self.amount,
            limit=self.limit,
            country=self.country,
            notes=self.notes,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_view_milestone(code: str, name: str) -> ViewMilestone:
    """Starts a view milestone in status open."""
    return ViewMilestone(
        code=code,
        name=name,
        currency="",
        contact_email="",
        ratio=0.0,
        amount=0.0,
        limit=0,
        country="",
        notes="",
        revision=0,
        status=ViewMilestoneStatus.OPEN,
    )


class ViewMilestoneRule(Protocol):
    """A rule a view milestone must pass. Check returns its problems, or none."""

    def check(self, item: ViewMilestone) -> list[str]: ...


@dataclass
class ViewMilestoneAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ViewMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class ViewMilestoneRatioRangeRule:
    min: float
    max: float

    def check(self, item: ViewMilestone) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class ViewMilestoneCurrencyLengthRule:
    max_length: int

    def check(self, item: ViewMilestone) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: ViewMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ViewMilestoneRequiredContactEmailRule:
    message: str

    def check(self, item: ViewMilestone) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewMilestoneRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ViewMilestone) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ViewMilestoneValidator:
    """Runs every rule of a view milestone."""

    rules: list[ViewMilestoneRule]

    def validate(self, item: ViewMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ViewMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_milestone_validator() -> ViewMilestoneValidator:
    return ViewMilestoneValidator(
        rules=[ViewMilestoneAllowedCodeRule(allowed=["batched", "adaptive", "fallback"]), ViewMilestoneRatioRangeRule(min=3.7, max=3896.6), ViewMilestoneCurrencyLengthRule(max_length=86400), ViewMilestoneCodePrefixRule(prefix="REF"), ViewMilestoneRequiredContactEmailRule(message="view milestone needs an entry"), ViewMilestoneRevisionRangeRule(min=32, max=120)],
    )


class ViewMilestoneStore(Protocol):
    """Keeps view milestones by code."""

    def find(self, code: str) -> ViewMilestone | None: ...

    def save(self, item: ViewMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewMilestone]: ...


@dataclass
class MemoryViewMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewMilestone]
    order: list[str]

    def find(self, code: str) -> ViewMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewMilestone) -> None:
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

    def list(self) -> list[ViewMilestone]:
        out: list[ViewMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_milestone_store() -> ViewMilestoneStore:
    return MemoryViewMilestoneStore(items={}, order=[])


@dataclass
class CachedViewMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewMilestoneStore
    entries: dict[str, ViewMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewMilestone]:
        return self.inner.list()


def new_cached_view_milestone_store(inner: MemoryViewMilestoneStore, ttl: int, clock: Clock) -> ViewMilestoneStore:
    return CachedViewMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewMilestoneQuery:
    """Selects view milestones. Empty fields match all."""

    country: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ViewMilestone) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewMilestone]) -> list[ViewMilestone]:
        matched: list[ViewMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_milestones(store: ViewMilestoneStore, query: ViewMilestoneQuery) -> list[ViewMilestone]:
    return query.apply(store.list())


class ViewMilestoneModifier(Protocol):
    """One step of the view milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewMilestone, value: float) -> float: ...


@dataclass
class PercentViewMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ViewMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryViewMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ViewMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingViewMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ViewMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumViewMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ViewMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ViewMilestoneLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: ViewMilestone, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class FlaggedViewMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ViewMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ViewMilestoneEngine:
    """Runs the view milestone steps in order and keeps a trace of each."""

    steps: list[ViewMilestoneModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ViewMilestone) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ViewMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_view_milestone_engine(flags: Registry) -> ViewMilestoneEngine:
    return ViewMilestoneEngine(
        steps=[PercentViewMilestoneAdjuster(percent=22.0), CountryViewMilestoneAdjuster(factors={"central": 1.05, "east": 0.75}), RoundingViewMilestoneAdjuster(step=5.0), MinimumViewMilestoneAdjuster(minimum=14.0), ViewMilestoneLimitOffsetAdjuster(weight=0.18), FlaggedViewMilestoneAdjuster(flags=flags, flag="view-milestone-global", percent=-6.8)],
        trace=[],
        floor=3.9,
        ceiling=42812.9,
    )


@dataclass
class ViewMilestoneView:
    """How screens and exports show a view milestone."""

    code: str
    name_text: str
    currency: str
    contact_email: str
    ratio_text: str
    amount: str
    limit: str
    country_text: str
    notes: str
    revision: str
    status_label: str


def to_view_milestone_view(item: ViewMilestone) -> ViewMilestoneView:
    return ViewMilestoneView(
        code=item.code,
        name_text=truncate(item.name, 120),
        currency=item.currency,
        contact_email=item.contact_email,
        ratio_text=format(item.ratio, ".2f"),
        amount=format(item.amount, ".2f"),
        limit=str(item.limit),
        country_text=truncate(item.country, 40),
        notes=item.notes,
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_view_milestone_views(items: list[ViewMilestone]) -> list[ViewMilestoneView]:
    views: list[ViewMilestoneView] = []
    for item in items:
        views.append(to_view_milestone_view(item))
    return views


def sum_view_milestone_view(view: ViewMilestoneView) -> float:
    parsed_ratio = float(view.ratio_text)
    parsed_amount = float(view.amount)
    parsed_limit = int(view.limit)
    return parsed_ratio + parsed_amount + float(parsed_limit)


@dataclass
class ViewMilestoneManager:
    """Moves view milestones through their life cycle and keeps a journal of what it did."""

    store: ViewMilestoneStore
    validator: ViewMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: ViewMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(ViewMilestoneStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ViewMilestoneStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view milestone {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_view_milestone_manager(store: ViewMilestoneStore, clock: Clock, flags: Registry) -> ViewMilestoneManager:
    return ViewMilestoneManager(
        store=store,
        validator=default_view_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_view_milestone_engine(flags),
    )


def view_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def view_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def summarize_dimension_mappings_for_milestone(items: list[DimensionMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_view_milestones_from_mapping(items: list[DimensionMapping]) -> list[ViewMilestone]:
    out: list[ViewMilestone] = []
    for item in items:
        derived = new_view_milestone(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def rank_view_milestone(item: ViewMilestone) -> str:
    return normalize_dimension_mapping_code(item.code)
