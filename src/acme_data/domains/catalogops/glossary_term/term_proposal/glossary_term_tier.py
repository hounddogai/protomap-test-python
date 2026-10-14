"""Glossary term tiers: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.classification_preference.default_classification_entry import (
    DefaultClassificationEntry,
    default_classification_entry_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlossaryTermTierStatus(StrEnum):
    """Where a glossary term tier is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlossaryTermTier:
    """A glossary term tier as the glossary term team keeps it."""

    code: str
    label: str
    quantity: int
    margin: float
    owner_id: str
    floor_value: float
    status: GlossaryTermTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermTierStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermTierStatus) -> bool:
        match self.status:
            case GlossaryTermTierStatus.PLANNED:
                match next_:
                    case GlossaryTermTierStatus.IN_PROGRESS | GlossaryTermTierStatus.COMPLETED:
                        return True
                return False
            case GlossaryTermTierStatus.SCHEDULED:
                return next_ == GlossaryTermTierStatus.IN_PROGRESS
            case GlossaryTermTierStatus.IN_PROGRESS:
                return next_ == GlossaryTermTierStatus.CANCELLED
            case GlossaryTermTierStatus.COMPLETED:
                match next_:
                    case GlossaryTermTierStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'glossary term tier'} {self.code}"

    def effective_total(self) -> float:
        return round(self.margin * float(self.quantity), 2)

    def copy(self) -> GlossaryTermTier:
        return GlossaryTermTier(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            margin=self.margin,
            owner_id=self.owner_id,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_glossary_term_tier(code: str, label: str) -> GlossaryTermTier:
    """Starts a glossary term tier in status planned."""
    return GlossaryTermTier(
        code=code,
        label=label,
        quantity=0,
        margin=0.0,
        owner_id="",
        floor_value=0.0,
        status=GlossaryTermTierStatus.PLANNED,
    )


class GlossaryTermTierRule(Protocol):
    """A rule a glossary term tier must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermTier) -> list[str]: ...


@dataclass
class GlossaryTermTierRequiredLabelRule:
    message: str

    def check(self, item: GlossaryTermTier) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermTierAllowedCodeRule:
    allowed: list[str]

    def check(self, item: GlossaryTermTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class GlossaryTermTierFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: GlossaryTermTier) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class GlossaryTermTierValidator:
    """Runs every rule of a glossary term tier."""

    rules: list[GlossaryTermTierRule]

    def validate(self, item: GlossaryTermTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlossaryTermTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_tier_validator() -> GlossaryTermTierValidator:
    return GlossaryTermTierValidator(
        rules=[GlossaryTermTierRequiredLabelRule(message="glossary term tier needs this field"), GlossaryTermTierAllowedCodeRule(allowed=["regional", "lenient", "global"]), GlossaryTermTierFloorValueRangeRule(min=8.2, max=2169.6)],
    )


class GlossaryTermTierStore(Protocol):
    """Keeps glossary term tiers by code."""

    def find(self, code: str) -> GlossaryTermTier | None: ...

    def save(self, item: GlossaryTermTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermTier]: ...


@dataclass
class MemoryGlossaryTermTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermTier]
    order: list[str]

    def find(self, code: str) -> GlossaryTermTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermTier) -> None:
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

    def list(self) -> list[GlossaryTermTier]:
        out: list[GlossaryTermTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_tier_store() -> GlossaryTermTierStore:
    return MemoryGlossaryTermTierStore(items={}, order=[])


@dataclass
class CachedGlossaryTermTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermTierStore
    entries: dict[str, GlossaryTermTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermTier]:
        return self.inner.list()


def new_cached_glossary_term_tier_store(
    inner: MemoryGlossaryTermTierStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermTierStore:
    return CachedGlossaryTermTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GlossaryTermTierQuery:
    """Selects glossary term tiers. Empty fields match all."""

    label: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermTier) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermTier]) -> list[GlossaryTermTier]:
        matched: list[GlossaryTermTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_tiers(store: GlossaryTermTierStore, query: GlossaryTermTierQuery) -> list[GlossaryTermTier]:
    return query.apply(store.list())


class GlossaryTermTierStep(Protocol):
    """One step of the glossary term tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermTier, value: float) -> float: ...


@dataclass
class CapGlossaryTermTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlossaryTermTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlossaryTermTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlossaryTermTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentGlossaryTermTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlossaryTermTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGlossaryTermTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlossaryTermTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelGlossaryTermTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: GlossaryTermTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredGlossaryTermTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlossaryTermTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlossaryTermTierEngine:
    """Runs the glossary term tier steps in order and keeps a trace of each."""

    steps: list[GlossaryTermTierStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlossaryTermTier) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlossaryTermTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_glossary_term_tier_engine(flags: Registry) -> GlossaryTermTierEngine:
    return GlossaryTermTierEngine(
        steps=[CapGlossaryTermTierAdjuster(cap=7279.0), FlaggedGlossaryTermTierAdjuster(flags=flags, flag="glossary-term-tier-strict", percent=-5.9), PercentGlossaryTermTierAdjuster(percent=-16.5), RoundingGlossaryTermTierAdjuster(step=0.25), LabelGlossaryTermTierAdjuster(factors={"online": 1.37}), TieredGlossaryTermTierAdjuster(bounds=[3092.0, 5511.0, 6773.0], rates=[1.13, 0.86, 0.96])],
        trace=[],
        floor=2.7,
        ceiling=8939.1,
    )


@dataclass
class GlossaryTermTierView:
    """How screens and exports show a glossary term tier."""

    code: str
    label_text: str
    quantity_text: str
    margin: str
    owner_id: str
    floor_value: str
    status_label: str


def to_glossary_term_tier_view(item: GlossaryTermTier) -> GlossaryTermTierView:
    return GlossaryTermTierView(
        code=item.code,
        label_text=item.label,
        quantity_text=str(item.quantity),
        margin=format(item.margin, ".2f"),
        owner_id=truncate(item.owner_id, 64),
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_tier_views(items: list[GlossaryTermTier]) -> list[GlossaryTermTierView]:
    views: list[GlossaryTermTierView] = []
    for item in items:
        views.append(to_glossary_term_tier_view(item))
    return views


def sum_glossary_term_tier_view(view: GlossaryTermTierView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_margin = float(view.margin)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_quantity) + parsed_margin + parsed_floor_value


@dataclass
class GlossaryTermTierReport:
    """Totals of glossary term tiers by label."""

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


def build_glossary_term_tier_report(
    title: str,
    items: list[GlossaryTermTier],
    clock: Clock,
) -> GlossaryTermTierReport:
    groups: dict[str, list[GlossaryTermTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlossaryTermTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return GlossaryTermTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlossaryTermTierManager:
    """Moves glossary term tiers through their life cycle and keeps a journal of what it did."""

    store: GlossaryTermTierStore
    validator: GlossaryTermTierValidator
    clock: Clock
    journal: list[str]
    engine: GlossaryTermTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlossaryTermTierStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlossaryTermTierStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term tier {code} not found")
        result = self.engine.run(item)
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


def new_glossary_term_tier_manager(
    store: GlossaryTermTierStore,
    clock: Clock,
    flags: Registry,
) -> GlossaryTermTierManager:
    return GlossaryTermTierManager(
        store=store,
        validator=default_glossary_term_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_glossary_term_tier_engine(flags),
    )


def glossary_term_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def glossary_term_tier_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def glossary_term_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def merge_glossary_term_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_default_classification_entries_for_tier(items: list[DefaultClassificationEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_glossary_term_tiers_from_entry(items: list[DefaultClassificationEntry]) -> list[GlossaryTermTier]:
    out: list[GlossaryTermTier] = []
    for item in items:
        derived = new_glossary_term_tier(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_glossary_term_tier(item: GlossaryTermTier) -> str:
    return default_classification_entry_bucket(item.effective_total())
