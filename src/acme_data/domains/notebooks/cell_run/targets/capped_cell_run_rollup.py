"""Capped cell run rollups: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedCellRunRollupStatus(StrEnum):
    """Where a capped cell run rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedCellRunRollup:
    """The record of a capped cell run rollup and its current status."""

    code: str
    label: str
    name: str
    job_id: str
    approved: bool
    retries: int
    summary: str
    maximum: float
    status: CappedCellRunRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCellRunRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedCellRunRollupStatus) -> bool:
        match self.status:
            case CappedCellRunRollupStatus.DRAFT:
                return next_ == CappedCellRunRollupStatus.PENDING or next_ == CappedCellRunRollupStatus.ACTIVE
            case CappedCellRunRollupStatus.PENDING:
                return next_ == CappedCellRunRollupStatus.SUSPENDED or next_ == CappedCellRunRollupStatus.CLOSED
            case CappedCellRunRollupStatus.ACTIVE:
                match next_:
                    case CappedCellRunRollupStatus.SUSPENDED | CappedCellRunRollupStatus.CLOSED:
                        return True
                return False
            case CappedCellRunRollupStatus.SUSPENDED:
                return next_ == CappedCellRunRollupStatus.CLOSED
        return False

    def move_to(self, next_: CappedCellRunRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped cell run rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_value(self) -> float:
        return round(self.maximum - float(self.retries), 2)

    def copy(self) -> CappedCellRunRollup:
        return CappedCellRunRollup(
            code=self.code,
            label=self.label,
            name=self.name,
            job_id=self.job_id,
            approved=self.approved,
            retries=self.retries,
            summary=self.summary,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_cell_run_rollup(code: str, label: str) -> CappedCellRunRollup:
    """Starts a capped cell run rollup in status draft."""
    return CappedCellRunRollup(
        code=code,
        label=label,
        name="",
        job_id="",
        approved=False,
        retries=0,
        summary="",
        maximum=0.0,
        status=CappedCellRunRollupStatus.DRAFT,
    )


class CappedCellRunRollupRule(Protocol):
    """A rule a capped cell run rollup must pass. Check returns its problems, or none."""

    def check(self, item: CappedCellRunRollup) -> list[str]: ...


@dataclass
class CappedCellRunRollupCodeLengthRule:
    max_length: int

    def check(self, item: CappedCellRunRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCellRunRollupRequiredJobIdRule:
    message: str

    def check(self, item: CappedCellRunRollup) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCellRunRollupRequiredLabelRule:
    message: str

    def check(self, item: CappedCellRunRollup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCellRunRollupMaximumRangeRule:
    min: float
    max: float

    def check(self, item: CappedCellRunRollup) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class CappedCellRunRollupLabelLengthRule:
    max_length: int

    def check(self, item: CappedCellRunRollup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCellRunRollupApprovedGuardRule:
    limit: int

    def check(self, item: CappedCellRunRollup) -> list[str]:
        if item.approved and item.retries > self.limit:
            return [f"retries {item.retries} exceeds {self.limit} while approved"]
        return []


@dataclass
class CappedCellRunRollupValidator:
    """Runs every rule of a capped cell run rollup."""

    rules: list[CappedCellRunRollupRule]

    def validate(self, item: CappedCellRunRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedCellRunRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCellRunRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_cell_run_rollup_validator() -> CappedCellRunRollupValidator:
    return CappedCellRunRollupValidator(
        rules=[CappedCellRunRollupCodeLengthRule(max_length=3600), CappedCellRunRollupRequiredJobIdRule(message="capped cell run rollup needs a value"), CappedCellRunRollupRequiredLabelRule(message="capped cell run rollup needs an entry"), CappedCellRunRollupMaximumRangeRule(min=3.1, max=3729.4), CappedCellRunRollupLabelLengthRule(max_length=80), CappedCellRunRollupApprovedGuardRule(limit=86400)],
    )


class CappedCellRunRollupStore(Protocol):
    """Keeps capped cell run rollups by code."""

    def find(self, code: str) -> CappedCellRunRollup | None: ...

    def save(self, item: CappedCellRunRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedCellRunRollup]: ...


@dataclass
class MemoryCappedCellRunRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedCellRunRollup]
    order: list[str]

    def find(self, code: str) -> CappedCellRunRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedCellRunRollup) -> None:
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

    def list(self) -> list[CappedCellRunRollup]:
        out: list[CappedCellRunRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_cell_run_rollup_store() -> CappedCellRunRollupStore:
    return MemoryCappedCellRunRollupStore(items={}, order=[])


@dataclass
class CachedCappedCellRunRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedCellRunRollupStore
    entries: dict[str, CappedCellRunRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedCellRunRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedCellRunRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedCellRunRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedCellRunRollup]:
        return self.inner.list()


def new_cached_capped_cell_run_rollup_store(
    inner: MemoryCappedCellRunRollupStore,
    ttl: int,
    clock: Clock,
) -> CappedCellRunRollupStore:
    return CachedCappedCellRunRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedCellRunRollupQuery:
    """Selects capped cell run rollups. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedCellRunRollup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedCellRunRollup]) -> list[CappedCellRunRollup]:
        matched: list[CappedCellRunRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_cell_run_rollups(
    store: CappedCellRunRollupStore,
    query: CappedCellRunRollupQuery,
) -> list[CappedCellRunRollup]:
    return query.apply(store.list())


@dataclass
class CappedCellRunRollupView:
    """How screens and exports show a capped cell run rollup."""

    code: str
    label: str
    name: str
    job_id: str
    approved: str
    retries: str
    summary_text: str
    maximum: str
    status_label: str


def to_capped_cell_run_rollup_view(item: CappedCellRunRollup) -> CappedCellRunRollupView:
    return CappedCellRunRollupView(
        code=item.code,
        label=truncate(item.label, 64),
        name=item.name,
        job_id=item.job_id,
        approved=f"{item.approved}",
        retries=str(item.retries),
        summary_text=truncate(item.summary, 40),
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_cell_run_rollup_views(items: list[CappedCellRunRollup]) -> list[CappedCellRunRollupView]:
    views: list[CappedCellRunRollupView] = []
    for item in items:
        views.append(to_capped_cell_run_rollup_view(item))
    return views


def sum_capped_cell_run_rollup_view(view: CappedCellRunRollupView) -> float:
    parsed_retries = int(view.retries)
    parsed_maximum = float(view.maximum)
    return float(parsed_retries) + parsed_maximum


@dataclass
class CappedCellRunRollupDesk:
    """Moves capped cell run rollups through their life cycle and keeps a journal of what it did."""

    store: CappedCellRunRollupStore
    validator: CappedCellRunRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped cell run rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedCellRunRollupStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped cell run rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedCellRunRollupStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_capped_cell_run_rollup_desk(store: CappedCellRunRollupStore, clock: Clock) -> CappedCellRunRollupDesk:
    return CappedCellRunRollupDesk(
        store=store,
        validator=default_capped_cell_run_rollup_validator(),
        clock=clock,
        journal=[],
    )


def capped_cell_run_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_capped_cell_run_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-cell-run-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_capped_cell_run_rollup(score: float) -> str:
    """Names the band a capped cell run rollup score falls in."""
    if score < 86.4:
        return "watch"
    if score < 96.1:
        return "medium"
    return "elevated"


def merge_capped_cell_run_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
