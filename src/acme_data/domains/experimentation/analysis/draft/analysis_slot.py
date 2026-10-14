"""Analysis slots: the record, its validation rules, stores, views, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.profile.default_experiment_manifest import (
    default_experiment_manifest_weight,
)
from acme_data.domains.experimentation.experiment.profile.experiment_profile import ExperimentProfile
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AnalysisSlotStatus(StrEnum):
    """Where a analysis slot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AnalysisSlot:
    """The record of a analysis slot and its current status."""

    code: str
    title: str
    amount: float
    revision: int
    currency: str
    reviewer: str
    dataset_id: str
    category: str
    minimum: float
    ends_at: int
    status: AnalysisSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisSlotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AnalysisSlotStatus) -> bool:
        match self.status:
            case AnalysisSlotStatus.CREATED:
                return next_ == AnalysisSlotStatus.VALIDATED or next_ == AnalysisSlotStatus.RETIRED
            case AnalysisSlotStatus.VALIDATED:
                return next_ == AnalysisSlotStatus.RETIRED
            case AnalysisSlotStatus.PUBLISHED:
                match next_:
                    case AnalysisSlotStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AnalysisSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_value(self) -> float:
        return round(float(self.ends_at) + self.amount, 2)

    def copy(self) -> AnalysisSlot:
        return AnalysisSlot(
            code=self.code,
            title=self.title,
            amount=self.amount,
            revision=self.revision,
            currency=self.currency,
            reviewer=self.reviewer,
            dataset_id=self.dataset_id,
            category=self.category,
            minimum=self.minimum,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_analysis_slot(code: str, title: str) -> AnalysisSlot:
    """Starts a analysis slot in status created."""
    return AnalysisSlot(
        code=code,
        title=title,
        amount=0.0,
        revision=0,
        currency="",
        reviewer="",
        dataset_id="",
        category="",
        minimum=0.0,
        ends_at=0,
        status=AnalysisSlotStatus.CREATED,
    )


class AnalysisSlotRule(Protocol):
    """A rule a analysis slot must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisSlot) -> list[str]: ...


@dataclass
class AnalysisSlotTitleLengthRule:
    max_length: int

    def check(self, item: AnalysisSlot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisSlotReviewerLengthRule:
    max_length: int

    def check(self, item: AnalysisSlot) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisSlotRequiredTitleRule:
    message: str

    def check(self, item: AnalysisSlot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisSlotValidator:
    """Runs every rule of a analysis slot."""

    rules: list[AnalysisSlotRule]

    def validate(self, item: AnalysisSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AnalysisSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_slot_validator() -> AnalysisSlotValidator:
    return AnalysisSlotValidator(
        rules=[AnalysisSlotTitleLengthRule(max_length=86400), AnalysisSlotReviewerLengthRule(max_length=1000), AnalysisSlotRequiredTitleRule(message="analysis slot needs an entry")],
    )


class AnalysisSlotStore(Protocol):
    """Keeps analysis slots by code."""

    def find(self, code: str) -> AnalysisSlot | None: ...

    def save(self, item: AnalysisSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisSlot]: ...


@dataclass
class MemoryAnalysisSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisSlot]
    order: list[str]

    def find(self, code: str) -> AnalysisSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisSlot) -> None:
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

    def list(self) -> list[AnalysisSlot]:
        out: list[AnalysisSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_slot_store() -> AnalysisSlotStore:
    return MemoryAnalysisSlotStore(items={}, order=[])


@dataclass
class CachedAnalysisSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisSlotStore
    entries: dict[str, AnalysisSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisSlot]:
        return self.inner.list()


def new_cached_analysis_slot_store(inner: MemoryAnalysisSlotStore, ttl: int, clock: Clock) -> AnalysisSlotStore:
    return CachedAnalysisSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisSlotQuery:
    """Selects analysis slots. Empty fields match all."""

    category: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisSlot) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisSlot]) -> list[AnalysisSlot]:
        matched: list[AnalysisSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_slots(store: AnalysisSlotStore, query: AnalysisSlotQuery) -> list[AnalysisSlot]:
    return query.apply(store.list())


@dataclass
class AnalysisSlotView:
    """How screens and exports show a analysis slot."""

    code: str
    title: str
    amount_text: str
    revision: str
    currency: str
    reviewer: str
    dataset_id_text: str
    category_text: str
    minimum_text: str
    ends_at_text: str
    status_label: str


def to_analysis_slot_view(item: AnalysisSlot) -> AnalysisSlotView:
    return AnalysisSlotView(
        code=item.code,
        title=item.title,
        amount_text=format(item.amount, ".2f"),
        revision=str(item.revision),
        currency=truncate(item.currency, 40),
        reviewer=item.reviewer,
        dataset_id_text=item.dataset_id,
        category_text=item.category,
        minimum_text=format(item.minimum, ".2f"),
        ends_at_text=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_analysis_slot_views(items: list[AnalysisSlot]) -> list[AnalysisSlotView]:
    views: list[AnalysisSlotView] = []
    for item in items:
        views.append(to_analysis_slot_view(item))
    return views


def sum_analysis_slot_view(view: AnalysisSlotView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_revision = int(view.revision)
    parsed_minimum = float(view.minimum_text)
    return parsed_amount + float(parsed_revision) + parsed_minimum


@dataclass
class AnalysisSlotReport:
    """Totals of analysis slots by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_analysis_slot_report(title: str, items: list[AnalysisSlot], clock: Clock) -> AnalysisSlotReport:
    groups: dict[str, list[AnalysisSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AnalysisSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return AnalysisSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AnalysisSlotWorkflow:
    """Moves analysis slots through their life cycle and keeps a journal of what it did."""

    store: AnalysisSlotStore
    validator: AnalysisSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisSlotStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisSlotStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_analysis_slot_workflow(store: AnalysisSlotStore, clock: Clock) -> AnalysisSlotWorkflow:
    return AnalysisSlotWorkflow(store=store, validator=default_analysis_slot_validator(), clock=clock, journal=[])


def analysis_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37741.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37741.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_analysis_slot_code(code: str) -> str:
    """Puts a analysis slot code in its canonical AS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AS-"):
        return clean
    return f"AS-{clean.replace(' ', '-')}"


def classify_analysis_slot(score: float) -> str:
    """Names the band a analysis slot score falls in."""
    if score < 26.5:
        return "ok"
    if score < 85.2:
        return "high"
    if score < 95.7:
        return "minimal"
    return "elevated"


def probe_analysis_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("analysis-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_experiment_profiles_for_slot(items: list[ExperimentProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_analysis_slots_from_profile(items: list[ExperimentProfile]) -> list[AnalysisSlot]:
    out: list[AnalysisSlot] = []
    for item in items:
        derived = new_analysis_slot(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def balance_analysis_slot(item: AnalysisSlot) -> float:
    return default_experiment_manifest_weight(7, True)
