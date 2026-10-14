"""Glossary term ledgers: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.reservation.classification_milestone import ClassificationMilestone
from acme_data.domains.catalogops.classification.reservation.scheduled_classification_reservation import (
    classify_scheduled_classification_reservation,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlossaryTermLedgerStatus(StrEnum):
    """Where a glossary term ledger is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlossaryTermLedger:
    """A glossary term ledger as the glossary term team keeps it."""

    code: str
    label: str
    name: str
    threshold: float
    margin: float
    expires_at: int
    owner_id: str
    freshness_hours: int
    status: GlossaryTermLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermLedgerStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermLedgerStatus) -> bool:
        match self.status:
            case GlossaryTermLedgerStatus.OPEN:
                return next_ == GlossaryTermLedgerStatus.IN_REVIEW or next_ == GlossaryTermLedgerStatus.RESOLVED
            case GlossaryTermLedgerStatus.IN_REVIEW:
                match next_:
                    case GlossaryTermLedgerStatus.REOPENED | GlossaryTermLedgerStatus.ARCHIVED:
                        return True
                return False
            case GlossaryTermLedgerStatus.RESOLVED:
                match next_:
                    case GlossaryTermLedgerStatus.REOPENED | GlossaryTermLedgerStatus.ARCHIVED:
                        return True
                return False
            case GlossaryTermLedgerStatus.REOPENED:
                return next_ == GlossaryTermLedgerStatus.ARCHIVED
        return False

    def move_to(self, next_: GlossaryTermLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'glossary term ledger'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.freshness_hours) * self.threshold, 2)

    def copy(self) -> GlossaryTermLedger:
        return GlossaryTermLedger(
            code=self.code,
            label=self.label,
            name=self.name,
            threshold=self.threshold,
            margin=self.margin,
            expires_at=self.expires_at,
            owner_id=self.owner_id,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_glossary_term_ledger(code: str, label: str) -> GlossaryTermLedger:
    """Starts a glossary term ledger in status open."""
    return GlossaryTermLedger(
        code=code,
        label=label,
        name="",
        threshold=0.0,
        margin=0.0,
        expires_at=0,
        owner_id="",
        freshness_hours=0,
        status=GlossaryTermLedgerStatus.OPEN,
    )


class GlossaryTermLedgerRule(Protocol):
    """A rule a glossary term ledger must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermLedger) -> list[str]: ...


@dataclass
class GlossaryTermLedgerMarginRangeRule:
    min: float
    max: float

    def check(self, item: GlossaryTermLedger) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlossaryTermLedgerThresholdRangeRule:
    min: float
    max: float

    def check(self, item: GlossaryTermLedger) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class GlossaryTermLedgerCodeLengthRule:
    max_length: int

    def check(self, item: GlossaryTermLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermLedgerNameLengthRule:
    max_length: int

    def check(self, item: GlossaryTermLedger) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermLedgerCodePrefixRule:
    prefix: str

    def check(self, item: GlossaryTermLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlossaryTermLedgerValidator:
    """Runs every rule of a glossary term ledger."""

    rules: list[GlossaryTermLedgerRule]

    def validate(self, item: GlossaryTermLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlossaryTermLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_ledger_validator() -> GlossaryTermLedgerValidator:
    return GlossaryTermLedgerValidator(
        rules=[GlossaryTermLedgerMarginRangeRule(min=9.7, max=477.2), GlossaryTermLedgerThresholdRangeRule(min=8.4, max=150.8), GlossaryTermLedgerCodeLengthRule(max_length=255), GlossaryTermLedgerNameLengthRule(max_length=80), GlossaryTermLedgerCodePrefixRule(prefix="OPS")],
    )


class GlossaryTermLedgerStore(Protocol):
    """Keeps glossary term ledgers by code."""

    def find(self, code: str) -> GlossaryTermLedger | None: ...

    def save(self, item: GlossaryTermLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermLedger]: ...


@dataclass
class MemoryGlossaryTermLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermLedger]
    order: list[str]

    def find(self, code: str) -> GlossaryTermLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermLedger) -> None:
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

    def list(self) -> list[GlossaryTermLedger]:
        out: list[GlossaryTermLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_ledger_store() -> GlossaryTermLedgerStore:
    return MemoryGlossaryTermLedgerStore(items={}, order=[])


@dataclass
class CachedGlossaryTermLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermLedgerStore
    entries: dict[str, GlossaryTermLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermLedger]:
        return self.inner.list()


def new_cached_glossary_term_ledger_store(
    inner: MemoryGlossaryTermLedgerStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermLedgerStore:
    return CachedGlossaryTermLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermLedgerQuery:
    """Selects glossary term ledgers. Empty fields match all."""

    label: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermLedger) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermLedger]) -> list[GlossaryTermLedger]:
        matched: list[GlossaryTermLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_ledgers(
    store: GlossaryTermLedgerStore,
    query: GlossaryTermLedgerQuery,
) -> list[GlossaryTermLedger]:
    return query.apply(store.list())


class GlossaryTermLedgerAdjuster(Protocol):
    """One step of the glossary term ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermLedger, value: float) -> float: ...


@dataclass
class LabelGlossaryTermLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: GlossaryTermLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlossaryTermLedgerFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: GlossaryTermLedger, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class TieredGlossaryTermLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlossaryTermLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumGlossaryTermLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlossaryTermLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingGlossaryTermLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlossaryTermLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentGlossaryTermLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlossaryTermLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlossaryTermLedgerEngine:
    """Runs the glossary term ledger steps in order and keeps a trace of each."""

    steps: list[GlossaryTermLedgerAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlossaryTermLedger) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlossaryTermLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_glossary_term_ledger_engine() -> GlossaryTermLedgerEngine:
    return GlossaryTermLedgerEngine(
        steps=[LabelGlossaryTermLedgerAdjuster(factors={"west": 1.22, "central": 0.95}), GlossaryTermLedgerFreshnessHoursOffsetAdjuster(weight=0.35), TieredGlossaryTermLedgerAdjuster(bounds=[5342.0, 6135.0, 6557.0, 8351.0], rates=[0.81, 1.01, 1.2, 1.15]), MinimumGlossaryTermLedgerAdjuster(minimum=37.8), RoundingGlossaryTermLedgerAdjuster(step=0.1), PercentGlossaryTermLedgerAdjuster(percent=-0.4)],
        trace=[],
        floor=0.5,
        ceiling=6791.4,
    )


@dataclass
class GlossaryTermLedgerView:
    """How screens and exports show a glossary term ledger."""

    code: str
    label_text: str
    name: str
    threshold: str
    margin_text: str
    expires_at: str
    owner_id_text: str
    freshness_hours_text: str
    status_label: str


def to_glossary_term_ledger_view(item: GlossaryTermLedger) -> GlossaryTermLedgerView:
    return GlossaryTermLedgerView(
        code=truncate(item.code, 80),
        label_text=item.label,
        name=item.name,
        threshold=format(item.threshold, ".2f"),
        margin_text=format(item.margin, ".2f"),
        expires_at=str(item.expires_at),
        owner_id_text=truncate(item.owner_id, 120),
        freshness_hours_text=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_ledger_views(items: list[GlossaryTermLedger]) -> list[GlossaryTermLedgerView]:
    views: list[GlossaryTermLedgerView] = []
    for item in items:
        views.append(to_glossary_term_ledger_view(item))
    return views


def sum_glossary_term_ledger_view(view: GlossaryTermLedgerView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_margin = float(view.margin_text)
    parsed_expires_at = int(view.expires_at)
    return parsed_threshold + parsed_margin + float(parsed_expires_at)


@dataclass
class GlossaryTermLedgerReport:
    """Totals of glossary term ledgers by label."""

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


def build_glossary_term_ledger_report(
    title: str,
    items: list[GlossaryTermLedger],
    clock: Clock,
) -> GlossaryTermLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return GlossaryTermLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlossaryTermLedgerWorkflow:
    """Moves glossary term ledgers through their life cycle and keeps a journal of what it did."""

    store: GlossaryTermLedgerStore
    validator: GlossaryTermLedgerValidator
    clock: Clock
    journal: list[str]
    engine: GlossaryTermLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlossaryTermLedgerStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlossaryTermLedgerStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term ledger {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_glossary_term_ledger_workflow(store: GlossaryTermLedgerStore, clock: Clock) -> GlossaryTermLedgerWorkflow:
    return GlossaryTermLedgerWorkflow(
        store=store,
        validator=default_glossary_term_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_glossary_term_ledger_engine(),
    )


def glossary_term_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 13150.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 13150.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_glossary_term_ledger(score: float) -> str:
    """Names the band a glossary term ledger score falls in."""
    if score < 3.3:
        return "minimal"
    if score < 6.3:
        return "high"
    return "watch"


def summarize_classification_milestones_for_ledger(items: list[ClassificationMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_glossary_term_ledgers_from_milestone(items: list[ClassificationMilestone]) -> list[GlossaryTermLedger]:
    out: list[GlossaryTermLedger] = []
    for item in items:
        derived = new_glossary_term_ledger(item.code + "-next", item.label())
        out.append(derived)
    return out


def plan_glossary_term_ledger(item: GlossaryTermLedger) -> str:
    return classify_scheduled_classification_reservation(item.projected_total())
