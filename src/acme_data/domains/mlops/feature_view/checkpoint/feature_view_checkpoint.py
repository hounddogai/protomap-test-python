"""Feature view checkpoints: the record, its validation rules, stores, views, reports, workflow, and policies."""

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


class FeatureViewCheckpointStatus(StrEnum):
    """Where a feature view checkpoint is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FeatureViewCheckpoint:
    """The record of a feature view checkpoint and its current status."""

    code: str
    title: str
    notes: str
    accuracy: float
    summary: str
    description: str
    phone: str
    status: FeatureViewCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewCheckpointStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewCheckpointStatus) -> bool:
        match self.status:
            case FeatureViewCheckpointStatus.NEW:
                return next_ == FeatureViewCheckpointStatus.DONE or next_ == FeatureViewCheckpointStatus.FAILED
            case FeatureViewCheckpointStatus.QUEUED:
                match next_:
                    case FeatureViewCheckpointStatus.RUNNING:
                        return True
                return False
            case FeatureViewCheckpointStatus.RUNNING:
                return next_ == FeatureViewCheckpointStatus.DONE or next_ == FeatureViewCheckpointStatus.FAILED
            case FeatureViewCheckpointStatus.DONE:
                return next_ == FeatureViewCheckpointStatus.FAILED
        return False

    def move_to(self, next_: FeatureViewCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return self.accuracy

    def copy(self) -> FeatureViewCheckpoint:
        return FeatureViewCheckpoint(
            code=self.code,
            title=self.title,
            notes=self.notes,
            accuracy=self.accuracy,
            summary=self.summary,
            description=self.description,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_feature_view_checkpoint(code: str, title: str) -> FeatureViewCheckpoint:
    """Starts a feature view checkpoint in status new."""
    return FeatureViewCheckpoint(
        code=code,
        title=title,
        notes="",
        accuracy=0.0,
        summary="",
        description="",
        phone="",
        status=FeatureViewCheckpointStatus.NEW,
    )


class FeatureViewCheckpointRule(Protocol):
    """A rule a feature view checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewCheckpoint) -> list[str]: ...


@dataclass
class FeatureViewCheckpointTitleLengthRule:
    max_length: int

    def check(self, item: FeatureViewCheckpoint) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewCheckpointRequiredTitleRule:
    message: str

    def check(self, item: FeatureViewCheckpoint) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewCheckpointRequiredNotesRule:
    message: str

    def check(self, item: FeatureViewCheckpoint) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewCheckpointRequiredCodeRule:
    message: str

    def check(self, item: FeatureViewCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewCheckpointValidator:
    """Runs every rule of a feature view checkpoint."""

    rules: list[FeatureViewCheckpointRule]

    def validate(self, item: FeatureViewCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FeatureViewCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_checkpoint_validator() -> FeatureViewCheckpointValidator:
    return FeatureViewCheckpointValidator(
        rules=[FeatureViewCheckpointTitleLengthRule(max_length=120), FeatureViewCheckpointRequiredTitleRule(message="feature view checkpoint needs a value"), FeatureViewCheckpointRequiredNotesRule(message="feature view checkpoint needs this field"), FeatureViewCheckpointRequiredCodeRule(message="feature view checkpoint needs an entry")],
    )


class FeatureViewCheckpointStore(Protocol):
    """Keeps feature view checkpoints by code."""

    def find(self, code: str) -> FeatureViewCheckpoint | None: ...

    def save(self, item: FeatureViewCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewCheckpoint]: ...


@dataclass
class MemoryFeatureViewCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewCheckpoint]
    order: list[str]

    def find(self, code: str) -> FeatureViewCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewCheckpoint) -> None:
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

    def list(self) -> list[FeatureViewCheckpoint]:
        out: list[FeatureViewCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_checkpoint_store() -> FeatureViewCheckpointStore:
    return MemoryFeatureViewCheckpointStore(items={}, order=[])


@dataclass
class CachedFeatureViewCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewCheckpointStore
    entries: dict[str, FeatureViewCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewCheckpoint]:
        return self.inner.list()


def new_cached_feature_view_checkpoint_store(
    inner: MemoryFeatureViewCheckpointStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewCheckpointStore:
    return CachedFeatureViewCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FeatureViewCheckpointQuery:
    """Selects feature view checkpoints. Empty fields match all."""

    title: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewCheckpoint) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewCheckpoint]) -> list[FeatureViewCheckpoint]:
        matched: list[FeatureViewCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_checkpoints(
    store: FeatureViewCheckpointStore,
    query: FeatureViewCheckpointQuery,
) -> list[FeatureViewCheckpoint]:
    return query.apply(store.list())


@dataclass
class FeatureViewCheckpointView:
    """How screens and exports show a feature view checkpoint."""

    code: str
    title_text: str
    notes: str
    accuracy: str
    summary: str
    description_text: str
    phone: str
    status_label: str


def to_feature_view_checkpoint_view(item: FeatureViewCheckpoint) -> FeatureViewCheckpointView:
    return FeatureViewCheckpointView(
        code=truncate(item.code, 80),
        title_text=item.title,
        notes=item.notes,
        accuracy=format(item.accuracy, ".2f"),
        summary=truncate(item.summary, 120),
        description_text=item.description,
        phone=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_checkpoint_views(items: list[FeatureViewCheckpoint]) -> list[FeatureViewCheckpointView]:
    views: list[FeatureViewCheckpointView] = []
    for item in items:
        views.append(to_feature_view_checkpoint_view(item))
    return views


def sum_feature_view_checkpoint_view(view: FeatureViewCheckpointView) -> float:
    parsed_accuracy = float(view.accuracy)
    return parsed_accuracy


@dataclass
class FeatureViewCheckpointReport:
    """Totals of feature view checkpoints by title."""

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


def build_feature_view_checkpoint_report(
    title: str,
    items: list[FeatureViewCheckpoint],
    clock: Clock,
) -> FeatureViewCheckpointReport:
    groups: dict[str, list[FeatureViewCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FeatureViewCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return FeatureViewCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FeatureViewCheckpointWorkflow:
    """Moves feature view checkpoints through their life cycle and keeps a journal of what it did."""

    store: FeatureViewCheckpointStore
    validator: FeatureViewCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(FeatureViewCheckpointStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FeatureViewCheckpointStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_feature_view_checkpoint_workflow(
    store: FeatureViewCheckpointStore,
    clock: Clock,
) -> FeatureViewCheckpointWorkflow:
    return FeatureViewCheckpointWorkflow(
        store=store,
        validator=default_feature_view_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def merge_feature_view_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_feature_view_checkpoint(score: float) -> str:
    """Names the band a feature view checkpoint score falls in."""
    if score < 36.5:
        return "low"
    if score < 65.7:
        return "watch"
    return "elevated"


def feature_view_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62620.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62620.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_feature_view_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("feature-view-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
