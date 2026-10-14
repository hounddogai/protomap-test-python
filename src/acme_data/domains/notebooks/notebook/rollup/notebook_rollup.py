"""Notebook rollups: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class NotebookRollupStatus(StrEnum):
    """Where a notebook rollup is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class NotebookRollup:
    """A notebook rollup. Its code is unique within a tenant."""

    code: str
    title: str
    ends_at: int
    updated_at: int
    budget: float
    grace_days: int
    description: str
    summary: str
    job_id: str
    dataset_id: str
    expires_at: int
    status: NotebookRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookRollupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: NotebookRollupStatus) -> bool:
        match self.status:
            case NotebookRollupStatus.PROPOSED:
                return next_ == NotebookRollupStatus.REJECTED
            case NotebookRollupStatus.APPROVED:
                match next_:
                    case NotebookRollupStatus.REJECTED | NotebookRollupStatus.WITHDRAWN:
                        return True
                return False
            case NotebookRollupStatus.REJECTED:
                return next_ == NotebookRollupStatus.WITHDRAWN
        return False

    def move_to(self, next_: NotebookRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_volume(self) -> float:
        return round(float(self.expires_at) - float(self.updated_at), 2)

    def copy(self) -> NotebookRollup:
        return NotebookRollup(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            updated_at=self.updated_at,
            budget=self.budget,
            grace_days=self.grace_days,
            description=self.description,
            summary=self.summary,
            job_id=self.job_id,
            dataset_id=self.dataset_id,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_notebook_rollup(code: str, title: str) -> NotebookRollup:
    """Starts a notebook rollup in status proposed."""
    return NotebookRollup(
        code=code,
        title=title,
        ends_at=0,
        updated_at=0,
        budget=0.0,
        grace_days=0,
        description="",
        summary="",
        job_id="",
        dataset_id="",
        expires_at=0,
        status=NotebookRollupStatus.PROPOSED,
    )


class NotebookRollupRule(Protocol):
    """A rule a notebook rollup must pass. Check returns its problems, or none."""

    def check(self, item: NotebookRollup) -> list[str]: ...


@dataclass
class NotebookRollupRequiredSummaryRule:
    message: str

    def check(self, item: NotebookRollup) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookRollupRequiredTitleRule:
    message: str

    def check(self, item: NotebookRollup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookRollupCodePrefixRule:
    prefix: str

    def check(self, item: NotebookRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class NotebookRollupTitleLengthRule:
    max_length: int

    def check(self, item: NotebookRollup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookRollupUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: NotebookRollup) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class NotebookRollupValidator:
    """Runs every rule of a notebook rollup."""

    rules: list[NotebookRollupRule]

    def validate(self, item: NotebookRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: NotebookRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_rollup_validator() -> NotebookRollupValidator:
    return NotebookRollupValidator(
        rules=[NotebookRollupRequiredSummaryRule(message="notebook rollup needs a value"), NotebookRollupRequiredTitleRule(message="notebook rollup needs an entry"), NotebookRollupCodePrefixRule(prefix="OPS"), NotebookRollupTitleLengthRule(max_length=255), NotebookRollupUpdatedAtRangeRule(min=64, max=86400)],
    )


class NotebookRollupStore(Protocol):
    """Keeps notebook rollups by code."""

    def find(self, code: str) -> NotebookRollup | None: ...

    def save(self, item: NotebookRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookRollup]: ...


@dataclass
class MemoryNotebookRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookRollup]
    order: list[str]

    def find(self, code: str) -> NotebookRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookRollup) -> None:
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

    def list(self) -> list[NotebookRollup]:
        out: list[NotebookRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_rollup_store() -> NotebookRollupStore:
    return MemoryNotebookRollupStore(items={}, order=[])


@dataclass
class CachedNotebookRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookRollupStore
    entries: dict[str, NotebookRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookRollup]:
        return self.inner.list()


def new_cached_notebook_rollup_store(
    inner: MemoryNotebookRollupStore,
    ttl: int,
    clock: Clock,
) -> NotebookRollupStore:
    return CachedNotebookRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookRollupQuery:
    """Selects notebook rollups. Empty fields match all."""

    title: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookRollup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookRollup]) -> list[NotebookRollup]:
        matched: list[NotebookRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_rollups(store: NotebookRollupStore, query: NotebookRollupQuery) -> list[NotebookRollup]:
    return query.apply(store.list())


class NotebookRollupAdjuster(Protocol):
    """One step of the notebook rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookRollup, value: float) -> float: ...


@dataclass
class NotebookRollupUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: NotebookRollup, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class CapNotebookRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: NotebookRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentNotebookRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: NotebookRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingNotebookRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: NotebookRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredNotebookRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: NotebookRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedNotebookRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: NotebookRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NotebookRollupEngine:
    """Runs the notebook rollup steps in order and keeps a trace of each."""

    steps: list[NotebookRollupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: NotebookRollup) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[NotebookRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_notebook_rollup_engine(flags: Registry) -> NotebookRollupEngine:
    return NotebookRollupEngine(
        steps=[NotebookRollupUpdatedAtOffsetAdjuster(weight=1.87), CapNotebookRollupAdjuster(cap=28398.0), PercentNotebookRollupAdjuster(percent=13.3), RoundingNotebookRollupAdjuster(step=0.5), TieredNotebookRollupAdjuster(bounds=[3511.0, 6823.0], rates=[1.06, 1.06]), FlaggedNotebookRollupAdjuster(flags=flags, flag="notebook-rollup-seasonal", percent=0.6)],
        trace=[],
        floor=2.7,
        ceiling=75311.3,
    )


@dataclass
class NotebookRollupView:
    """How screens and exports show a notebook rollup."""

    code: str
    title: str
    ends_at: str
    updated_at: str
    budget_text: str
    grace_days: str
    description_text: str
    summary_text: str
    job_id: str
    dataset_id: str
    expires_at: str
    status_label: str


def to_notebook_rollup_view(item: NotebookRollup) -> NotebookRollupView:
    return NotebookRollupView(
        code=item.code,
        title=item.title,
        ends_at=str(item.ends_at),
        updated_at=str(item.updated_at),
        budget_text=format(item.budget, ".2f"),
        grace_days=str(item.grace_days),
        description_text=item.description,
        summary_text=item.summary,
        job_id=truncate(item.job_id, 64),
        dataset_id=item.dataset_id,
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_notebook_rollup_views(items: list[NotebookRollup]) -> list[NotebookRollupView]:
    views: list[NotebookRollupView] = []
    for item in items:
        views.append(to_notebook_rollup_view(item))
    return views


def sum_notebook_rollup_view(view: NotebookRollupView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_updated_at = int(view.updated_at)
    parsed_budget = float(view.budget_text)
    return float(parsed_ends_at) + float(parsed_updated_at) + parsed_budget


@dataclass
class NotebookRollupService:
    """Moves notebook rollups through their life cycle and keeps a journal of what it did."""

    store: NotebookRollupStore
    validator: NotebookRollupValidator
    clock: Clock
    journal: list[str]
    engine: NotebookRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookRollupStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookRollupStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook rollup {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_notebook_rollup_service(store: NotebookRollupStore, clock: Clock, flags: Registry) -> NotebookRollupService:
    return NotebookRollupService(
        store=store,
        validator=default_notebook_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_notebook_rollup_engine(flags),
    )


def notebook_rollup_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_notebook_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
