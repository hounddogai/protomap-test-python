"""Incident drafts: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.preference.capped_expectation_segment import (
    classify_capped_expectation_segment,
)
from acme_data.domains.quality.expectation.preference.expectation_preference import ExpectationPreference
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IncidentDraftStatus(StrEnum):
    """Where a incident draft is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class IncidentDraft:
    """The record of a incident draft and its current status."""

    code: str
    label: str
    title: str
    score: float
    region: str
    approved: bool
    status: IncidentDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentDraftStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: IncidentDraftStatus) -> bool:
        match self.status:
            case IncidentDraftStatus.NEW:
                match next_:
                    case IncidentDraftStatus.DONE | IncidentDraftStatus.FAILED:
                        return True
                return False
            case IncidentDraftStatus.QUEUED:
                return next_ == IncidentDraftStatus.DONE or next_ == IncidentDraftStatus.FAILED
            case IncidentDraftStatus.RUNNING:
                match next_:
                    case IncidentDraftStatus.DONE:
                        return True
                return False
            case IncidentDraftStatus.DONE:
                match next_:
                    case IncidentDraftStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: IncidentDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> IncidentDraft:
        return IncidentDraft(
            code=self.code,
            label=self.label,
            title=self.title,
            score=self.score,
            region=self.region,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_incident_draft(code: str, label: str) -> IncidentDraft:
    """Starts a incident draft in status new."""
    return IncidentDraft(
        code=code,
        label=label,
        title="",
        score=0.0,
        region="",
        approved=False,
        status=IncidentDraftStatus.NEW,
    )


class IncidentDraftRule(Protocol):
    """A rule a incident draft must pass. Check returns its problems, or none."""

    def check(self, item: IncidentDraft) -> list[str]: ...


@dataclass
class IncidentDraftScoreRangeRule:
    min: float
    max: float

    def check(self, item: IncidentDraft) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IncidentDraftRequiredCodeRule:
    message: str

    def check(self, item: IncidentDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentDraftCodePrefixRule:
    prefix: str

    def check(self, item: IncidentDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IncidentDraftCodeLengthRule:
    max_length: int

    def check(self, item: IncidentDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentDraftRequiredTitleRule:
    message: str

    def check(self, item: IncidentDraft) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentDraftApprovedGuardRule:
    limit: float

    def check(self, item: IncidentDraft) -> list[str]:
        if item.approved and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while approved"]
        return []


@dataclass
class IncidentDraftValidator:
    """Runs every rule of a incident draft."""

    rules: list[IncidentDraftRule]

    def validate(self, item: IncidentDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IncidentDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_draft_validator() -> IncidentDraftValidator:
    return IncidentDraftValidator(
        rules=[IncidentDraftScoreRangeRule(min=3.3, max=3437.0), IncidentDraftRequiredCodeRule(message="incident draft needs an entry"), IncidentDraftCodePrefixRule(prefix="OPS"), IncidentDraftCodeLengthRule(max_length=86400), IncidentDraftRequiredTitleRule(message="incident draft needs an entry"), IncidentDraftApprovedGuardRule(limit=6.9)],
    )


class IncidentDraftStore(Protocol):
    """Keeps incident drafts by code."""

    def find(self, code: str) -> IncidentDraft | None: ...

    def save(self, item: IncidentDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentDraft]: ...


@dataclass
class MemoryIncidentDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentDraft]
    order: list[str]

    def find(self, code: str) -> IncidentDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentDraft) -> None:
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

    def list(self) -> list[IncidentDraft]:
        out: list[IncidentDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_draft_store() -> IncidentDraftStore:
    return MemoryIncidentDraftStore(items={}, order=[])


@dataclass
class CachedIncidentDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentDraftStore
    entries: dict[str, IncidentDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentDraft]:
        return self.inner.list()


def new_cached_incident_draft_store(inner: MemoryIncidentDraftStore, ttl: int, clock: Clock) -> IncidentDraftStore:
    return CachedIncidentDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentDraftQuery:
    """Selects incident drafts. Empty fields match all."""

    region: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentDraft) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentDraft]) -> list[IncidentDraft]:
        matched: list[IncidentDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_drafts(store: IncidentDraftStore, query: IncidentDraftQuery) -> list[IncidentDraft]:
    return query.apply(store.list())


class IncidentDraftModifier(Protocol):
    """One step of the incident draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentDraft, value: float) -> float: ...


@dataclass
class CapIncidentDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IncidentDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentIncidentDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IncidentDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumIncidentDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IncidentDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class IncidentDraftScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: IncidentDraft, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class RegionIncidentDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: IncidentDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class IncidentDraftEngine:
    """Runs the incident draft steps in order and keeps a trace of each."""

    steps: list[IncidentDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: IncidentDraft) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IncidentDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_incident_draft_engine() -> IncidentDraftEngine:
    return IncidentDraftEngine(
        steps=[CapIncidentDraftAdjuster(cap=46406.0), PercentIncidentDraftAdjuster(percent=11.8), MinimumIncidentDraftAdjuster(minimum=3.9), IncidentDraftScoreOffsetAdjuster(weight=0.49), RegionIncidentDraftAdjuster(factors={"north": 0.74, "retail": 1.19})],
        trace=[],
        floor=2.2,
        ceiling=57277.1,
    )


@dataclass
class IncidentDraftView:
    """How screens and exports show a incident draft."""

    code: str
    label: str
    title: str
    score: str
    region: str
    approved_text: str
    status_label: str


def to_incident_draft_view(item: IncidentDraft) -> IncidentDraftView:
    return IncidentDraftView(
        code=item.code,
        label=truncate(item.label, 64),
        title=item.title,
        score=format(item.score, ".2f"),
        region=truncate(item.region, 64),
        approved_text=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_incident_draft_views(items: list[IncidentDraft]) -> list[IncidentDraftView]:
    views: list[IncidentDraftView] = []
    for item in items:
        views.append(to_incident_draft_view(item))
    return views


def sum_incident_draft_view(view: IncidentDraftView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class IncidentDraftReport:
    """Totals of incident drafts by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_incident_draft_report(title: str, items: list[IncidentDraft], clock: Clock) -> IncidentDraftReport:
    groups: dict[str, list[IncidentDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IncidentDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return IncidentDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IncidentDraftCoordinator:
    """Moves incident drafts through their life cycle and keeps a journal of what it did."""

    store: IncidentDraftStore
    validator: IncidentDraftValidator
    clock: Clock
    journal: list[str]
    engine: IncidentDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(IncidentDraftStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IncidentDraftStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident draft {code} not found")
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


def new_incident_draft_coordinator(store: IncidentDraftStore, clock: Clock) -> IncidentDraftCoordinator:
    return IncidentDraftCoordinator(
        store=store,
        validator=default_incident_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_incident_draft_engine(),
    )


def merge_incident_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def incident_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76997.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76997.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_incident_draft(score: float) -> str:
    """Names the band a incident draft score falls in."""
    if score < 18.1:
        return "elevated"
    if score < 18.1:
        return "medium"
    if score < 89.5:
        return "critical"
    return "watch"


def summarize_expectation_preferences_for_draft(items: list[ExpectationPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_incident_drafts_from_preference(items: list[ExpectationPreference]) -> list[IncidentDraft]:
    out: list[IncidentDraft] = []
    for item in items:
        derived = new_incident_draft(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_incident_draft(item: IncidentDraft) -> str:
    return classify_capped_expectation_segment(item.measured_value())
