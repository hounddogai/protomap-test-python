"""Cursor summaries: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.connector_draft.strict_connector_draft import (
    StrictConnectorDraft,
    strict_connector_draft_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class CursorSummaryStatus(StrEnum):
    """Where a cursor summary is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CursorSummary:
    """The record of a cursor summary and its current status."""

    code: str
    name: str
    dataset_id: str
    retries: int
    source: str
    status: CursorSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorSummaryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CursorSummaryStatus) -> bool:
        match self.status:
            case CursorSummaryStatus.OPEN:
                return next_ == CursorSummaryStatus.REOPENED or next_ == CursorSummaryStatus.ARCHIVED
            case CursorSummaryStatus.IN_REVIEW:
                return next_ == CursorSummaryStatus.REOPENED or next_ == CursorSummaryStatus.ARCHIVED
            case CursorSummaryStatus.RESOLVED:
                return next_ == CursorSummaryStatus.REOPENED or next_ == CursorSummaryStatus.ARCHIVED
            case CursorSummaryStatus.REOPENED:
                return next_ == CursorSummaryStatus.ARCHIVED
        return False

    def move_to(self, next_: CursorSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'cursor summary'} {self.code}"

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> CursorSummary:
        return CursorSummary(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            retries=self.retries,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_cursor_summary(code: str, name: str) -> CursorSummary:
    """Starts a cursor summary in status open."""
    return CursorSummary(code=code, name=name, dataset_id="", retries=0, source="", status=CursorSummaryStatus.OPEN)


class CursorSummaryRule(Protocol):
    """A rule a cursor summary must pass. Check returns its problems, or none."""

    def check(self, item: CursorSummary) -> list[str]: ...


@dataclass
class CursorSummaryRequiredCodeRule:
    message: str

    def check(self, item: CursorSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorSummaryCodePrefixRule:
    prefix: str

    def check(self, item: CursorSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CursorSummaryCodeLengthRule:
    max_length: int

    def check(self, item: CursorSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorSummaryRequiredSourceRule:
    message: str

    def check(self, item: CursorSummary) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorSummaryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CursorSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class CursorSummaryNameLengthRule:
    max_length: int

    def check(self, item: CursorSummary) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorSummaryValidator:
    """Runs every rule of a cursor summary."""

    rules: list[CursorSummaryRule]

    def validate(self, item: CursorSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CursorSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_summary_validator() -> CursorSummaryValidator:
    return CursorSummaryValidator(
        rules=[CursorSummaryRequiredCodeRule(message="cursor summary needs an entry"), CursorSummaryCodePrefixRule(prefix="OPS"), CursorSummaryCodeLengthRule(max_length=86400), CursorSummaryRequiredSourceRule(message="cursor summary needs an entry"), CursorSummaryAllowedCodeRule(allowed=[]), CursorSummaryNameLengthRule(max_length=86400)],
    )


class CursorSummaryStore(Protocol):
    """Keeps cursor summaries by code."""

    def find(self, code: str) -> CursorSummary | None: ...

    def save(self, item: CursorSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorSummary]: ...


@dataclass
class MemoryCursorSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorSummary]
    order: list[str]

    def find(self, code: str) -> CursorSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorSummary) -> None:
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

    def list(self) -> list[CursorSummary]:
        out: list[CursorSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_summary_store() -> CursorSummaryStore:
    return MemoryCursorSummaryStore(items={}, order=[])


@dataclass
class CachedCursorSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorSummaryStore
    entries: dict[str, CursorSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorSummary]:
        return self.inner.list()


def new_cached_cursor_summary_store(inner: MemoryCursorSummaryStore, ttl: int, clock: Clock) -> CursorSummaryStore:
    return CachedCursorSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorSummaryQuery:
    """Selects cursor summaries. Empty fields match all."""

    source: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: CursorSummary) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorSummary]) -> list[CursorSummary]:
        matched: list[CursorSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_summaries(store: CursorSummaryStore, query: CursorSummaryQuery) -> list[CursorSummary]:
    return query.apply(store.list())


class CursorSummaryAdjuster(Protocol):
    """One step of the cursor summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorSummary, value: float) -> float: ...


@dataclass
class MinimumCursorSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CursorSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SourceCursorSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: CursorSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedCursorSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CursorSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CursorSummaryEngine:
    """Runs the cursor summary steps in order and keeps a trace of each."""

    steps: list[CursorSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CursorSummary) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CursorSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_cursor_summary_engine(flags: Registry) -> CursorSummaryEngine:
    return CursorSummaryEngine(
        steps=[MinimumCursorSummaryAdjuster(minimum=36.8), SourceCursorSummaryAdjuster(factors={"central": 0.8}), FlaggedCursorSummaryAdjuster(flags=flags, flag="cursor-summary-fallback", percent=-6.8)],
        trace=[],
        floor=4.9,
        ceiling=23174.5,
    )


@dataclass
class CursorSummaryView:
    """How screens and exports show a cursor summary."""

    code: str
    name: str
    dataset_id: str
    retries_text: str
    source_text: str
    status_label: str


def to_cursor_summary_view(item: CursorSummary) -> CursorSummaryView:
    return CursorSummaryView(
        code=item.code,
        name=item.name,
        dataset_id=truncate(item.dataset_id, 40),
        retries_text=str(item.retries),
        source_text=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_cursor_summary_views(items: list[CursorSummary]) -> list[CursorSummaryView]:
    views: list[CursorSummaryView] = []
    for item in items:
        views.append(to_cursor_summary_view(item))
    return views


def sum_cursor_summary_view(view: CursorSummaryView) -> float:
    parsed_retries = int(view.retries_text)
    return float(parsed_retries)


@dataclass
class CursorSummaryWorkflow:
    """Moves cursor summaries through their life cycle and keeps a journal of what it did."""

    store: CursorSummaryStore
    validator: CursorSummaryValidator
    clock: Clock
    journal: list[str]
    engine: CursorSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(CursorSummaryStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CursorSummaryStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor summary {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_cursor_summary_workflow(store: CursorSummaryStore, clock: Clock, flags: Registry) -> CursorSummaryWorkflow:
    return CursorSummaryWorkflow(
        store=store,
        validator=default_cursor_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_cursor_summary_engine(flags),
    )


def merge_cursor_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_cursor_summary(score: float) -> str:
    """Names the band a cursor summary score falls in."""
    if score < 21.9:
        return "medium"
    if score < 47.0:
        return "watch"
    if score < 57.4:
        return "elevated"
    if score < 81.8:
        return "high"
    return "low"


def summarize_strict_connector_drafts_for_summary(items: list[StrictConnectorDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_cursor_summaries_from_draft(items: list[StrictConnectorDraft]) -> list[CursorSummary]:
    out: list[CursorSummary] = []
    for item in items:
        derived = new_cursor_summary(item.code + "-draft", item.label())
        out.append(derived)
    return out


def settle_cursor_summary(item: CursorSummary) -> float:
    return strict_connector_draft_weight(3, True)
