"""Training run milestones: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.metric.primary_rollback_notice import (
    PrimaryRollbackNotice,
    primary_rollback_notice_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TrainingRunMilestoneStatus(StrEnum):
    """Where a training run milestone is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TrainingRunMilestone:
    """One training run milestone, with what the planners need to act on it."""

    code: str
    title: str
    checksum: str
    maximum: float
    created_at: int
    minimum: float
    external_ref: str
    visible: bool
    expires_at: int
    status: TrainingRunMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunMilestoneStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunMilestoneStatus) -> bool:
        match self.status:
            case TrainingRunMilestoneStatus.CREATED:
                match next_:
                    case TrainingRunMilestoneStatus.PUBLISHED | TrainingRunMilestoneStatus.RETIRED:
                        return True
                return False
            case TrainingRunMilestoneStatus.VALIDATED:
                return next_ == TrainingRunMilestoneStatus.PUBLISHED
            case TrainingRunMilestoneStatus.PUBLISHED:
                match next_:
                    case TrainingRunMilestoneStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TrainingRunMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_exposure(self) -> float:
        return round(self.maximum + self.minimum, 2)

    def copy(self) -> TrainingRunMilestone:
        return TrainingRunMilestone(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            maximum=self.maximum,
            created_at=self.created_at,
            minimum=self.minimum,
            external_ref=self.external_ref,
            visible=self.visible,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_training_run_milestone(code: str, title: str) -> TrainingRunMilestone:
    """Starts a training run milestone in status created."""
    return TrainingRunMilestone(
        code=code,
        title=title,
        checksum="",
        maximum=0.0,
        created_at=0,
        minimum=0.0,
        external_ref="",
        visible=False,
        expires_at=0,
        status=TrainingRunMilestoneStatus.CREATED,
    )


class TrainingRunMilestoneRule(Protocol):
    """A rule a training run milestone must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunMilestone) -> list[str]: ...


@dataclass
class TrainingRunMilestoneExternalRefLengthRule:
    max_length: int

    def check(self, item: TrainingRunMilestone) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunMilestoneMinimumRangeRule:
    min: float
    max: float

    def check(self, item: TrainingRunMilestone) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunMilestoneTitleLengthRule:
    max_length: int

    def check(self, item: TrainingRunMilestone) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunMilestoneRequiredExternalRefRule:
    message: str

    def check(self, item: TrainingRunMilestone) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunMilestoneVisibleGuardRule:
    limit: float

    def check(self, item: TrainingRunMilestone) -> list[str]:
        if item.visible and item.maximum > self.limit:
            return [f"maximum {item.maximum} exceeds {self.limit} while visible"]
        return []


@dataclass
class TrainingRunMilestoneChecksumLengthRule:
    max_length: int

    def check(self, item: TrainingRunMilestone) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunMilestoneValidator:
    """Runs every rule of a training run milestone."""

    rules: list[TrainingRunMilestoneRule]

    def validate(self, item: TrainingRunMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TrainingRunMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_milestone_validator() -> TrainingRunMilestoneValidator:
    return TrainingRunMilestoneValidator(
        rules=[TrainingRunMilestoneExternalRefLengthRule(max_length=3600), TrainingRunMilestoneMinimumRangeRule(min=6.2, max=4198.6), TrainingRunMilestoneTitleLengthRule(max_length=80), TrainingRunMilestoneRequiredExternalRefRule(message="training run milestone needs a value"), TrainingRunMilestoneVisibleGuardRule(limit=9.5), TrainingRunMilestoneChecksumLengthRule(max_length=32)],
    )


class TrainingRunMilestoneStore(Protocol):
    """Keeps training run milestones by code."""

    def find(self, code: str) -> TrainingRunMilestone | None: ...

    def save(self, item: TrainingRunMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunMilestone]: ...


@dataclass
class MemoryTrainingRunMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunMilestone]
    order: list[str]

    def find(self, code: str) -> TrainingRunMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunMilestone) -> None:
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

    def list(self) -> list[TrainingRunMilestone]:
        out: list[TrainingRunMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_milestone_store() -> TrainingRunMilestoneStore:
    return MemoryTrainingRunMilestoneStore(items={}, order=[])


@dataclass
class CachedTrainingRunMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunMilestoneStore
    entries: dict[str, TrainingRunMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunMilestone]:
        return self.inner.list()


def new_cached_training_run_milestone_store(
    inner: MemoryTrainingRunMilestoneStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunMilestoneStore:
    return CachedTrainingRunMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TrainingRunMilestoneQuery:
    """Selects training run milestones. Empty fields match all."""

    title: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunMilestone) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunMilestone]) -> list[TrainingRunMilestone]:
        matched: list[TrainingRunMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_milestones(
    store: TrainingRunMilestoneStore,
    query: TrainingRunMilestoneQuery,
) -> list[TrainingRunMilestone]:
    return query.apply(store.list())


@dataclass
class TrainingRunMilestoneView:
    """How screens and exports show a training run milestone."""

    code: str
    title_text: str
    checksum: str
    maximum: str
    created_at: str
    minimum: str
    external_ref: str
    visible: str
    expires_at: str
    status_label: str


def to_training_run_milestone_view(item: TrainingRunMilestone) -> TrainingRunMilestoneView:
    return TrainingRunMilestoneView(
        code=item.code,
        title_text=item.title,
        checksum=item.checksum,
        maximum=format(item.maximum, ".2f"),
        created_at=str(item.created_at),
        minimum=format(item.minimum, ".2f"),
        external_ref=truncate(item.external_ref, 80),
        visible=f"{item.visible}",
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_training_run_milestone_views(items: list[TrainingRunMilestone]) -> list[TrainingRunMilestoneView]:
    views: list[TrainingRunMilestoneView] = []
    for item in items:
        views.append(to_training_run_milestone_view(item))
    return views


def sum_training_run_milestone_view(view: TrainingRunMilestoneView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_created_at = int(view.created_at)
    parsed_minimum = float(view.minimum)
    return parsed_maximum + float(parsed_created_at) + parsed_minimum


@dataclass
class TrainingRunMilestoneReport:
    """Totals of training run milestones by title."""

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


def build_training_run_milestone_report(
    title: str,
    items: list[TrainingRunMilestone],
    clock: Clock,
) -> TrainingRunMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return TrainingRunMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TrainingRunMilestoneWorkflow:
    """Moves training run milestones through their life cycle and keeps a journal of what it did."""

    store: TrainingRunMilestoneStore
    validator: TrainingRunMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(TrainingRunMilestoneStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TrainingRunMilestoneStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_training_run_milestone_workflow(
    store: TrainingRunMilestoneStore,
    clock: Clock,
) -> TrainingRunMilestoneWorkflow:
    return TrainingRunMilestoneWorkflow(
        store=store,
        validator=default_training_run_milestone_validator(),
        clock=clock,
        journal=[],
    )


def training_run_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def probe_training_run_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("training-run-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def training_run_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62827.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62827.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_primary_rollback_notices_for_milestone(items: list[PrimaryRollbackNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_training_run_milestones_from_notice(items: list[PrimaryRollbackNotice]) -> list[TrainingRunMilestone]:
    out: list[TrainingRunMilestone] = []
    for item in items:
        derived = new_training_run_milestone(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def estimate_training_run_milestone(item: TrainingRunMilestone) -> str:
    return primary_rollback_notice_bucket(item.net_exposure())
