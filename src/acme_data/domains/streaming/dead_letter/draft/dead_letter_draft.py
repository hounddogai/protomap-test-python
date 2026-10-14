"""Dead letter drafts: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DeadLetterDraftStatus(StrEnum):
    """Where a dead letter draft is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DeadLetterDraft:
    """A dead letter draft. Its code is unique within a tenant."""

    code: str
    title: str
    dataset_id: str
    schema_version: int
    pinned: bool
    status: DeadLetterDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterDraftStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterDraftStatus) -> bool:
        match self.status:
            case DeadLetterDraftStatus.CREATED:
                return next_ == DeadLetterDraftStatus.VALIDATED or next_ == DeadLetterDraftStatus.PUBLISHED
            case DeadLetterDraftStatus.VALIDATED:
                match next_:
                    case DeadLetterDraftStatus.PUBLISHED | DeadLetterDraftStatus.RETIRED:
                        return True
                return False
            case DeadLetterDraftStatus.PUBLISHED:
                match next_:
                    case DeadLetterDraftStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DeadLetterDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> DeadLetterDraft:
        return DeadLetterDraft(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            schema_version=self.schema_version,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_dead_letter_draft(code: str, title: str) -> DeadLetterDraft:
    """Starts a dead letter draft in status created."""
    return DeadLetterDraft(
        code=code,
        title=title,
        dataset_id="",
        schema_version=0,
        pinned=False,
        status=DeadLetterDraftStatus.CREATED,
    )


class DeadLetterDraftRule(Protocol):
    """A rule a dead letter draft must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterDraft) -> list[str]: ...


@dataclass
class DeadLetterDraftSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: DeadLetterDraft) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterDraftPinnedGuardRule:
    limit: int

    def check(self, item: DeadLetterDraft) -> list[str]:
        if item.pinned and item.schema_version > self.limit:
            return [f"schema version {item.schema_version} exceeds {self.limit} while pinned"]
        return []


@dataclass
class DeadLetterDraftDatasetIdLengthRule:
    max_length: int

    def check(self, item: DeadLetterDraft) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterDraftCodeLengthRule:
    max_length: int

    def check(self, item: DeadLetterDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterDraftRequiredTitleRule:
    message: str

    def check(self, item: DeadLetterDraft) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterDraftValidator:
    """Runs every rule of a dead letter draft."""

    rules: list[DeadLetterDraftRule]

    def validate(self, item: DeadLetterDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeadLetterDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_draft_validator() -> DeadLetterDraftValidator:
    return DeadLetterDraftValidator(
        rules=[DeadLetterDraftSchemaVersionRangeRule(min=16, max=86400), DeadLetterDraftPinnedGuardRule(limit=255), DeadLetterDraftDatasetIdLengthRule(max_length=86400), DeadLetterDraftCodeLengthRule(max_length=86400), DeadLetterDraftRequiredTitleRule(message="dead letter draft needs a value")],
    )


class DeadLetterDraftStore(Protocol):
    """Keeps dead letter drafts by code."""

    def find(self, code: str) -> DeadLetterDraft | None: ...

    def save(self, item: DeadLetterDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterDraft]: ...


@dataclass
class MemoryDeadLetterDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterDraft]
    order: list[str]

    def find(self, code: str) -> DeadLetterDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterDraft) -> None:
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

    def list(self) -> list[DeadLetterDraft]:
        out: list[DeadLetterDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_draft_store() -> DeadLetterDraftStore:
    return MemoryDeadLetterDraftStore(items={}, order=[])


@dataclass
class CachedDeadLetterDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterDraftStore
    entries: dict[str, DeadLetterDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterDraft]:
        return self.inner.list()


def new_cached_dead_letter_draft_store(
    inner: MemoryDeadLetterDraftStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterDraftStore:
    return CachedDeadLetterDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterDraftQuery:
    """Selects dead letter drafts. Empty fields match all."""

    title: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterDraft) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterDraft]) -> list[DeadLetterDraft]:
        matched: list[DeadLetterDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_drafts(store: DeadLetterDraftStore, query: DeadLetterDraftQuery) -> list[DeadLetterDraft]:
    return query.apply(store.list())


class DeadLetterDraftStep(Protocol):
    """One step of the dead letter draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterDraft, value: float) -> float: ...


@dataclass
class TitleDeadLetterDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DeadLetterDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentDeadLetterDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeadLetterDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDeadLetterDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeadLetterDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DeadLetterDraftEngine:
    """Runs the dead letter draft steps in order and keeps a trace of each."""

    steps: list[DeadLetterDraftStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DeadLetterDraft) -> float:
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

    def evaluate_all(self, items: list[DeadLetterDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_dead_letter_draft_engine() -> DeadLetterDraftEngine:
    return DeadLetterDraftEngine(
        steps=[TitleDeadLetterDraftAdjuster(factors={"online": 1.29, "south": 1.1, "north": 1.01}), PercentDeadLetterDraftAdjuster(percent=-20.3), MinimumDeadLetterDraftAdjuster(minimum=40.4)],
        trace=[],
        floor=0.3,
        ceiling=44062.3,
    )


@dataclass
class DeadLetterDraftView:
    """How screens and exports show a dead letter draft."""

    code: str
    title: str
    dataset_id: str
    schema_version: str
    pinned: str
    status_label: str


def to_dead_letter_draft_view(item: DeadLetterDraft) -> DeadLetterDraftView:
    return DeadLetterDraftView(
        code=item.code,
        title=item.title,
        dataset_id=truncate(item.dataset_id, 80),
        schema_version=str(item.schema_version),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_draft_views(items: list[DeadLetterDraft]) -> list[DeadLetterDraftView]:
    views: list[DeadLetterDraftView] = []
    for item in items:
        views.append(to_dead_letter_draft_view(item))
    return views


def sum_dead_letter_draft_view(view: DeadLetterDraftView) -> float:
    parsed_schema_version = int(view.schema_version)
    return float(parsed_schema_version)


@dataclass
class DeadLetterDraftReport:
    """Totals of dead letter drafts by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_dead_letter_draft_report(title: str, items: list[DeadLetterDraft], clock: Clock) -> DeadLetterDraftReport:
    groups: dict[str, list[DeadLetterDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DeadLetterDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return DeadLetterDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DeadLetterDraftCoordinator:
    """Moves dead letter drafts through their life cycle and keeps a journal of what it did."""

    store: DeadLetterDraftStore
    validator: DeadLetterDraftValidator
    clock: Clock
    journal: list[str]
    engine: DeadLetterDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeadLetterDraftStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeadLetterDraftStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter draft {code} not found")
        result = self.engine.evaluate(item)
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


def new_dead_letter_draft_coordinator(store: DeadLetterDraftStore, clock: Clock) -> DeadLetterDraftCoordinator:
    return DeadLetterDraftCoordinator(
        store=store,
        validator=default_dead_letter_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_dead_letter_draft_engine(),
    )


def classify_dead_letter_draft(score: float) -> str:
    """Names the band a dead letter draft score falls in."""
    if score < 14.3:
        return "ok"
    if score < 15.1:
        return "watch"
    if score < 29.9:
        return "low"
    if score < 46.6:
        return "high"
    return "critical"


def merge_dead_letter_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def dead_letter_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def dead_letter_draft_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
