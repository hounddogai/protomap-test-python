"""Training run exceptions: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.tier.deployment_tier import DeploymentTier, classify_deployment_tier
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TrainingRunExceptionStatus(StrEnum):
    """Where a training run exception is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TrainingRunException:
    """A training run exception as the training run team keeps it."""

    code: str
    name: str
    row_count: int
    updated_at: int
    external_ref: str
    status: TrainingRunExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunExceptionStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunExceptionStatus) -> bool:
        match self.status:
            case TrainingRunExceptionStatus.IDLE:
                return next_ == TrainingRunExceptionStatus.WARMING or next_ == TrainingRunExceptionStatus.DRAINING
            case TrainingRunExceptionStatus.WARMING:
                return next_ == TrainingRunExceptionStatus.STOPPED
            case TrainingRunExceptionStatus.READY:
                match next_:
                    case TrainingRunExceptionStatus.STOPPED:
                        return True
                return False
            case TrainingRunExceptionStatus.DRAINING:
                match next_:
                    case TrainingRunExceptionStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: TrainingRunExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_exposure(self) -> float:
        return round(float(self.row_count) + float(self.updated_at), 2)

    def copy(self) -> TrainingRunException:
        return TrainingRunException(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            updated_at=self.updated_at,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_training_run_exception(code: str, name: str) -> TrainingRunException:
    """Starts a training run exception in status idle."""
    return TrainingRunException(
        code=code,
        name=name,
        row_count=0,
        updated_at=0,
        external_ref="",
        status=TrainingRunExceptionStatus.IDLE,
    )


class TrainingRunExceptionRule(Protocol):
    """A rule a training run exception must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunException) -> list[str]: ...


@dataclass
class TrainingRunExceptionUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunException) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunExceptionExternalRefLengthRule:
    max_length: int

    def check(self, item: TrainingRunException) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunExceptionNameLengthRule:
    max_length: int

    def check(self, item: TrainingRunException) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunExceptionRequiredNameRule:
    message: str

    def check(self, item: TrainingRunException) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunExceptionValidator:
    """Runs every rule of a training run exception."""

    rules: list[TrainingRunExceptionRule]

    def validate(self, item: TrainingRunException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TrainingRunException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_exception_validator() -> TrainingRunExceptionValidator:
    return TrainingRunExceptionValidator(
        rules=[TrainingRunExceptionUpdatedAtRangeRule(min=64, max=86400), TrainingRunExceptionExternalRefLengthRule(max_length=86400), TrainingRunExceptionNameLengthRule(max_length=120), TrainingRunExceptionRequiredNameRule(message="training run exception needs an entry")],
    )


class TrainingRunExceptionStore(Protocol):
    """Keeps training run exceptions by code."""

    def find(self, code: str) -> TrainingRunException | None: ...

    def save(self, item: TrainingRunException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunException]: ...


@dataclass
class MemoryTrainingRunExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunException]
    order: list[str]

    def find(self, code: str) -> TrainingRunException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunException) -> None:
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

    def list(self) -> list[TrainingRunException]:
        out: list[TrainingRunException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_exception_store() -> TrainingRunExceptionStore:
    return MemoryTrainingRunExceptionStore(items={}, order=[])


@dataclass
class CachedTrainingRunExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunExceptionStore
    entries: dict[str, TrainingRunException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunException]:
        return self.inner.list()


def new_cached_training_run_exception_store(
    inner: MemoryTrainingRunExceptionStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunExceptionStore:
    return CachedTrainingRunExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TrainingRunExceptionQuery:
    """Selects training run exceptions. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunException) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunException]) -> list[TrainingRunException]:
        matched: list[TrainingRunException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_exceptions(
    store: TrainingRunExceptionStore,
    query: TrainingRunExceptionQuery,
) -> list[TrainingRunException]:
    return query.apply(store.list())


@dataclass
class TrainingRunExceptionView:
    """How screens and exports show a training run exception."""

    code: str
    name_text: str
    row_count: str
    updated_at_text: str
    external_ref: str
    status_label: str


def to_training_run_exception_view(item: TrainingRunException) -> TrainingRunExceptionView:
    return TrainingRunExceptionView(
        code=item.code,
        name_text=truncate(item.name, 120),
        row_count=str(item.row_count),
        updated_at_text=str(item.updated_at),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_training_run_exception_views(items: list[TrainingRunException]) -> list[TrainingRunExceptionView]:
    views: list[TrainingRunExceptionView] = []
    for item in items:
        views.append(to_training_run_exception_view(item))
    return views


def sum_training_run_exception_view(view: TrainingRunExceptionView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_row_count) + float(parsed_updated_at)


@dataclass
class TrainingRunExceptionReport:
    """Totals of training run exceptions by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_training_run_exception_report(
    title: str,
    items: list[TrainingRunException],
    clock: Clock,
) -> TrainingRunExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return TrainingRunExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TrainingRunExceptionManager:
    """Moves training run exceptions through their life cycle and keeps a journal of what it did."""

    store: TrainingRunExceptionStore
    validator: TrainingRunExceptionValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(TrainingRunExceptionStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TrainingRunExceptionStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_training_run_exception_manager(
    store: TrainingRunExceptionStore,
    clock: Clock,
) -> TrainingRunExceptionManager:
    return TrainingRunExceptionManager(
        store=store,
        validator=default_training_run_exception_validator(),
        clock=clock,
        journal=[],
    )


def merge_training_run_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_training_run_exception(score: float) -> str:
    """Names the band a training run exception score falls in."""
    if score < 23.3:
        return "minimal"
    if score < 51.0:
        return "elevated"
    if score < 75.5:
        return "critical"
    return "medium"


def summarize_deployment_tiers_for_exception(items: list[DeploymentTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_training_run_exceptions_from_tier(items: list[DeploymentTier]) -> list[TrainingRunException]:
    out: list[TrainingRunException] = []
    for item in items:
        derived = new_training_run_exception(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_training_run_exception(item: TrainingRunException) -> str:
    return classify_deployment_tier(item.projected_exposure())
