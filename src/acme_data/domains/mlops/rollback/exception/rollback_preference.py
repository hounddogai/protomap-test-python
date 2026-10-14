"""Rollback preferences: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollbackPreferenceStatus(StrEnum):
    """Where a rollback preference is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollbackPreference:
    """A rollback preference as the rollback team keeps it."""

    code: str
    label: str
    sample_rate: float
    batch_size: int
    drift: float
    status: RollbackPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackPreferenceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollbackPreferenceStatus) -> bool:
        match self.status:
            case RollbackPreferenceStatus.DRAFT:
                return next_ == RollbackPreferenceStatus.SUSPENDED
            case RollbackPreferenceStatus.PENDING:
                return next_ == RollbackPreferenceStatus.ACTIVE or next_ == RollbackPreferenceStatus.CLOSED
            case RollbackPreferenceStatus.ACTIVE:
                return next_ == RollbackPreferenceStatus.SUSPENDED or next_ == RollbackPreferenceStatus.CLOSED
            case RollbackPreferenceStatus.SUSPENDED:
                return next_ == RollbackPreferenceStatus.CLOSED
        return False

    def move_to(self, next_: RollbackPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rollback preference'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.batch_size) - self.sample_rate, 2)

    def copy(self) -> RollbackPreference:
        return RollbackPreference(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            batch_size=self.batch_size,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rollback_preference(code: str, label: str) -> RollbackPreference:
    """Starts a rollback preference in status draft."""
    return RollbackPreference(
        code=code,
        label=label,
        sample_rate=0.0,
        batch_size=0,
        drift=0.0,
        status=RollbackPreferenceStatus.DRAFT,
    )


class RollbackPreferenceRule(Protocol):
    """A rule a rollback preference must pass. Check returns its problems, or none."""

    def check(self, item: RollbackPreference) -> list[str]: ...


@dataclass
class RollbackPreferenceBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: RollbackPreference) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class RollbackPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: RollbackPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackPreferenceRequiredLabelRule:
    message: str

    def check(self, item: RollbackPreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: RollbackPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollbackPreferenceLabelLengthRule:
    max_length: int

    def check(self, item: RollbackPreference) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackPreferenceDriftRangeRule:
    min: float
    max: float

    def check(self, item: RollbackPreference) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollbackPreferenceValidator:
    """Runs every rule of a rollback preference."""

    rules: list[RollbackPreferenceRule]

    def validate(self, item: RollbackPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollbackPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_preference_validator() -> RollbackPreferenceValidator:
    return RollbackPreferenceValidator(
        rules=[RollbackPreferenceBatchSizeRangeRule(min=120, max=255), RollbackPreferenceCodeLengthRule(max_length=32), RollbackPreferenceRequiredLabelRule(message="rollback preference needs this field"), RollbackPreferenceCodePrefixRule(prefix="ACM"), RollbackPreferenceLabelLengthRule(max_length=32), RollbackPreferenceDriftRangeRule(min=5.9, max=1824.6)],
    )


class RollbackPreferenceStore(Protocol):
    """Keeps rollback preferences by code."""

    def find(self, code: str) -> RollbackPreference | None: ...

    def save(self, item: RollbackPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackPreference]: ...


@dataclass
class MemoryRollbackPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackPreference]
    order: list[str]

    def find(self, code: str) -> RollbackPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackPreference) -> None:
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

    def list(self) -> list[RollbackPreference]:
        out: list[RollbackPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_preference_store() -> RollbackPreferenceStore:
    return MemoryRollbackPreferenceStore(items={}, order=[])


@dataclass
class CachedRollbackPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackPreferenceStore
    entries: dict[str, RollbackPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackPreference]:
        return self.inner.list()


def new_cached_rollback_preference_store(
    inner: MemoryRollbackPreferenceStore,
    ttl: int,
    clock: Clock,
) -> RollbackPreferenceStore:
    return CachedRollbackPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollbackPreferenceQuery:
    """Selects rollback preferences. Empty fields match all."""

    label: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackPreference) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackPreference]) -> list[RollbackPreference]:
        matched: list[RollbackPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_preferences(
    store: RollbackPreferenceStore,
    query: RollbackPreferenceQuery,
) -> list[RollbackPreference]:
    return query.apply(store.list())


@dataclass
class RollbackPreferenceReport:
    """Totals of rollback preferences by label."""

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


def build_rollback_preference_report(
    title: str,
    items: list[RollbackPreference],
    clock: Clock,
) -> RollbackPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return RollbackPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollbackPreferenceCoordinator:
    """Moves rollback preferences through their life cycle and keeps a journal of what it did."""

    store: RollbackPreferenceStore
    validator: RollbackPreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollbackPreferenceStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollbackPreferenceStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_rollback_preference_coordinator(
    store: RollbackPreferenceStore,
    clock: Clock,
) -> RollbackPreferenceCoordinator:
    return RollbackPreferenceCoordinator(
        store=store,
        validator=default_rollback_preference_validator(),
        clock=clock,
        journal=[],
    )


def rollback_preference_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def rollback_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_rollback_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rollback-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
