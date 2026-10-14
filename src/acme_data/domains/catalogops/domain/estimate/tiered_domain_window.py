"""Tiered domain windows: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.term_summary.glossary_term_proposal import GlossaryTermProposal
from acme_data.domains.catalogops.glossary_term.term_summary.lenient_glossary_term_summary import (
    lenient_glossary_term_summary_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredDomainWindowStatus(StrEnum):
    """Where a tiered domain window is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredDomainWindow:
    """One tiered domain window, with what the planners need to act on it."""

    code: str
    label: str
    owner_id: str
    ends_at: int
    column: str
    threshold: float
    name: str
    discount: float
    status: TieredDomainWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredDomainWindowStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredDomainWindowStatus) -> bool:
        match self.status:
            case TieredDomainWindowStatus.IDLE:
                match next_:
                    case TieredDomainWindowStatus.DRAINING | TieredDomainWindowStatus.STOPPED:
                        return True
                return False
            case TieredDomainWindowStatus.WARMING:
                match next_:
                    case TieredDomainWindowStatus.READY:
                        return True
                return False
            case TieredDomainWindowStatus.READY:
                return next_ == TieredDomainWindowStatus.STOPPED
            case TieredDomainWindowStatus.DRAINING:
                match next_:
                    case TieredDomainWindowStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredDomainWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered domain window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_volume(self) -> float:
        return round(self.discount * float(self.ends_at), 2)

    def copy(self) -> TieredDomainWindow:
        return TieredDomainWindow(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            ends_at=self.ends_at,
            column=self.column,
            threshold=self.threshold,
            name=self.name,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_domain_window(code: str, label: str) -> TieredDomainWindow:
    """Starts a tiered domain window in status idle."""
    return TieredDomainWindow(
        code=code,
        label=label,
        owner_id="",
        ends_at=0,
        column="",
        threshold=0.0,
        name="",
        discount=0.0,
        status=TieredDomainWindowStatus.IDLE,
    )


class TieredDomainWindowRule(Protocol):
    """A rule a tiered domain window must pass. Check returns its problems, or none."""

    def check(self, item: TieredDomainWindow) -> list[str]: ...


@dataclass
class TieredDomainWindowEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredDomainWindow) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class TieredDomainWindowAllowedNameRule:
    allowed: list[str]

    def check(self, item: TieredDomainWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is duplicated"]
        return []


@dataclass
class TieredDomainWindowLabelLengthRule:
    max_length: int

    def check(self, item: TieredDomainWindow) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredDomainWindowRequiredColumnRule:
    message: str

    def check(self, item: TieredDomainWindow) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredDomainWindowCodeLengthRule:
    max_length: int

    def check(self, item: TieredDomainWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredDomainWindowValidator:
    """Runs every rule of a tiered domain window."""

    rules: list[TieredDomainWindowRule]

    def validate(self, item: TieredDomainWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredDomainWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredDomainWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_domain_window_validator() -> TieredDomainWindowValidator:
    return TieredDomainWindowValidator(
        rules=[TieredDomainWindowEndsAtRangeRule(min=32, max=1000), TieredDomainWindowAllowedNameRule(allowed=["pending"]), TieredDomainWindowLabelLengthRule(max_length=3600), TieredDomainWindowRequiredColumnRule(message="tiered domain window needs a value"), TieredDomainWindowCodeLengthRule(max_length=1000)],
    )


class TieredDomainWindowStore(Protocol):
    """Keeps tiered domain windows by code."""

    def find(self, code: str) -> TieredDomainWindow | None: ...

    def save(self, item: TieredDomainWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredDomainWindow]: ...


@dataclass
class MemoryTieredDomainWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredDomainWindow]
    order: list[str]

    def find(self, code: str) -> TieredDomainWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredDomainWindow) -> None:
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

    def list(self) -> list[TieredDomainWindow]:
        out: list[TieredDomainWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_domain_window_store() -> TieredDomainWindowStore:
    return MemoryTieredDomainWindowStore(items={}, order=[])


@dataclass
class CachedTieredDomainWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredDomainWindowStore
    entries: dict[str, TieredDomainWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredDomainWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredDomainWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredDomainWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredDomainWindow]:
        return self.inner.list()


def new_cached_tiered_domain_window_store(
    inner: MemoryTieredDomainWindowStore,
    ttl: int,
    clock: Clock,
) -> TieredDomainWindowStore:
    return CachedTieredDomainWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredDomainWindowQuery:
    """Selects tiered domain windows. Empty fields match all."""

    label: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredDomainWindow) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredDomainWindow]) -> list[TieredDomainWindow]:
        matched: list[TieredDomainWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_domain_windows(
    store: TieredDomainWindowStore,
    query: TieredDomainWindowQuery,
) -> list[TieredDomainWindow]:
    return query.apply(store.list())


class TieredDomainWindowAdjuster(Protocol):
    """One step of the tiered domain window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredDomainWindow, value: float) -> float: ...


@dataclass
class FlaggedTieredDomainWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredDomainWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentTieredDomainWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredDomainWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTieredDomainWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredDomainWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredDomainWindowEngine:
    """Runs the tiered domain window steps in order and keeps a trace of each."""

    steps: list[TieredDomainWindowAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredDomainWindow) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[TieredDomainWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_domain_window_engine(flags: Registry) -> TieredDomainWindowEngine:
    return TieredDomainWindowEngine(
        steps=[FlaggedTieredDomainWindowAdjuster(flags=flags, flag="tiered-domain-window-primary", percent=-4.4), PercentTieredDomainWindowAdjuster(percent=-7.5), CapTieredDomainWindowAdjuster(cap=43705.0)],
        trace=[],
        floor=0.9,
        ceiling=61348.4,
    )


@dataclass
class TieredDomainWindowView:
    """How screens and exports show a tiered domain window."""

    code: str
    label: str
    owner_id: str
    ends_at_text: str
    column: str
    threshold_text: str
    name_text: str
    discount_text: str
    status_label: str


def to_tiered_domain_window_view(item: TieredDomainWindow) -> TieredDomainWindowView:
    return TieredDomainWindowView(
        code=item.code,
        label=item.label,
        owner_id=item.owner_id,
        ends_at_text=str(item.ends_at),
        column=item.column,
        threshold_text=format(item.threshold, ".2f"),
        name_text=item.name,
        discount_text=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_domain_window_views(items: list[TieredDomainWindow]) -> list[TieredDomainWindowView]:
    views: list[TieredDomainWindowView] = []
    for item in items:
        views.append(to_tiered_domain_window_view(item))
    return views


def sum_tiered_domain_window_view(view: TieredDomainWindowView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_threshold = float(view.threshold_text)
    parsed_discount = float(view.discount_text)
    return float(parsed_ends_at) + parsed_threshold + parsed_discount


@dataclass
class TieredDomainWindowReport:
    """Totals of tiered domain windows by label."""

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


def build_tiered_domain_window_report(
    title: str,
    items: list[TieredDomainWindow],
    clock: Clock,
) -> TieredDomainWindowReport:
    groups: dict[str, list[TieredDomainWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredDomainWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return TieredDomainWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredDomainWindowService:
    """Moves tiered domain windows through their life cycle and keeps a journal of what it did."""

    store: TieredDomainWindowStore
    validator: TieredDomainWindowValidator
    clock: Clock
    journal: list[str]
    engine: TieredDomainWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered domain window {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredDomainWindowStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered domain window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredDomainWindowStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered domain window {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_domain_window_service(
    store: TieredDomainWindowStore,
    clock: Clock,
    flags: Registry,
) -> TieredDomainWindowService:
    return TieredDomainWindowService(
        store=store,
        validator=default_tiered_domain_window_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_domain_window_engine(flags),
    )


def merge_tiered_domain_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_domain_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 38700.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 38700.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tiered_domain_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def summarize_glossary_term_proposals_for_window(items: list[GlossaryTermProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_tiered_domain_windows_from_proposal(items: list[GlossaryTermProposal]) -> list[TieredDomainWindow]:
    out: list[TieredDomainWindow] = []
    for item in items:
        derived = new_tiered_domain_window(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def project_tiered_domain_window(item: TieredDomainWindow) -> float:
    return lenient_glossary_term_summary_weight(3, True)
