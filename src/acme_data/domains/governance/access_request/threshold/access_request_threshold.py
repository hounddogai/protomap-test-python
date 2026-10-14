"""Access request thresholds: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AccessRequestThresholdStatus(StrEnum):
    """Where a access request threshold is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AccessRequestThreshold:
    """A access request threshold. Its code is unique within a tenant."""

    code: str
    name: str
    quantity: int
    floor_value: float
    null_ratio: float
    owner_id: str
    pinned: bool
    sequence: int
    ratio: float
    duration_minutes: int
    category: str
    status: AccessRequestThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestThresholdStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestThresholdStatus) -> bool:
        match self.status:
            case AccessRequestThresholdStatus.PLANNED:
                match next_:
                    case AccessRequestThresholdStatus.CANCELLED:
                        return True
                return False
            case AccessRequestThresholdStatus.SCHEDULED:
                return next_ == AccessRequestThresholdStatus.IN_PROGRESS
            case AccessRequestThresholdStatus.IN_PROGRESS:
                return next_ == AccessRequestThresholdStatus.CANCELLED
            case AccessRequestThresholdStatus.COMPLETED:
                match next_:
                    case AccessRequestThresholdStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: AccessRequestThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_load(self) -> float:
        return round(self.null_ratio * self.floor_value, 2)

    def copy(self) -> AccessRequestThreshold:
        return AccessRequestThreshold(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            floor_value=self.floor_value,
            null_ratio=self.null_ratio,
            owner_id=self.owner_id,
            pinned=self.pinned,
            sequence=self.sequence,
            ratio=self.ratio,
            duration_minutes=self.duration_minutes,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_access_request_threshold(code: str, name: str) -> AccessRequestThreshold:
    """Starts a access request threshold in status planned."""
    return AccessRequestThreshold(
        code=code,
        name=name,
        quantity=0,
        floor_value=0.0,
        null_ratio=0.0,
        owner_id="",
        pinned=False,
        sequence=0,
        ratio=0.0,
        duration_minutes=0,
        category="",
        status=AccessRequestThresholdStatus.PLANNED,
    )


class AccessRequestThresholdRule(Protocol):
    """A rule a access request threshold must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestThreshold) -> list[str]: ...


@dataclass
class AccessRequestThresholdSequenceRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestThreshold) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AccessRequestThresholdRequiredCategoryRule:
    message: str

    def check(self, item: AccessRequestThreshold) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestThresholdCodeLengthRule:
    max_length: int

    def check(self, item: AccessRequestThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestThresholdValidator:
    """Runs every rule of a access request threshold."""

    rules: list[AccessRequestThresholdRule]

    def validate(self, item: AccessRequestThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AccessRequestThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_threshold_validator() -> AccessRequestThresholdValidator:
    return AccessRequestThresholdValidator(
        rules=[AccessRequestThresholdSequenceRangeRule(min=16, max=32), AccessRequestThresholdRequiredCategoryRule(message="access request threshold needs a value"), AccessRequestThresholdCodeLengthRule(max_length=80)],
    )


class AccessRequestThresholdStore(Protocol):
    """Keeps access request thresholds by code."""

    def find(self, code: str) -> AccessRequestThreshold | None: ...

    def save(self, item: AccessRequestThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestThreshold]: ...


@dataclass
class MemoryAccessRequestThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestThreshold]
    order: list[str]

    def find(self, code: str) -> AccessRequestThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestThreshold) -> None:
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

    def list(self) -> list[AccessRequestThreshold]:
        out: list[AccessRequestThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_threshold_store() -> AccessRequestThresholdStore:
    return MemoryAccessRequestThresholdStore(items={}, order=[])


@dataclass
class CachedAccessRequestThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestThresholdStore
    entries: dict[str, AccessRequestThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestThreshold]:
        return self.inner.list()


def new_cached_access_request_threshold_store(
    inner: MemoryAccessRequestThresholdStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestThresholdStore:
    return CachedAccessRequestThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestThresholdQuery:
    """Selects access request thresholds. Empty fields match all."""

    category: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestThreshold) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestThreshold]) -> list[AccessRequestThreshold]:
        matched: list[AccessRequestThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_thresholds(
    store: AccessRequestThresholdStore,
    query: AccessRequestThresholdQuery,
) -> list[AccessRequestThreshold]:
    return query.apply(store.list())


@dataclass
class AccessRequestThresholdView:
    """How screens and exports show a access request threshold."""

    code_text: str
    name_text: str
    quantity: str
    floor_value_text: str
    null_ratio: str
    owner_id: str
    pinned_text: str
    sequence_text: str
    ratio: str
    duration_minutes: str
    category: str
    status_label: str


def to_access_request_threshold_view(item: AccessRequestThreshold) -> AccessRequestThresholdView:
    return AccessRequestThresholdView(
        code_text=truncate(item.code, 64),
        name_text=item.name,
        quantity=str(item.quantity),
        floor_value_text=format(item.floor_value, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        owner_id=item.owner_id,
        pinned_text=f"{item.pinned}",
        sequence_text=str(item.sequence),
        ratio=format(item.ratio, ".2f"),
        duration_minutes=str(item.duration_minutes),
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_access_request_threshold_views(items: list[AccessRequestThreshold]) -> list[AccessRequestThresholdView]:
    views: list[AccessRequestThresholdView] = []
    for item in items:
        views.append(to_access_request_threshold_view(item))
    return views


def sum_access_request_threshold_view(view: AccessRequestThresholdView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_floor_value = float(view.floor_value_text)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_quantity) + parsed_floor_value + parsed_null_ratio


@dataclass
class AccessRequestThresholdReport:
    """Totals of access request thresholds by category."""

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


def build_access_request_threshold_report(
    title: str,
    items: list[AccessRequestThreshold],
    clock: Clock,
) -> AccessRequestThresholdReport:
    groups: dict[str, list[AccessRequestThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AccessRequestThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return AccessRequestThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AccessRequestThresholdService:
    """Moves access request thresholds through their life cycle and keeps a journal of what it did."""

    store: AccessRequestThresholdStore
    validator: AccessRequestThresholdValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(AccessRequestThresholdStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AccessRequestThresholdStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_access_request_threshold_service(
    store: AccessRequestThresholdStore,
    clock: Clock,
) -> AccessRequestThresholdService:
    return AccessRequestThresholdService(
        store=store,
        validator=default_access_request_threshold_validator(),
        clock=clock,
        journal=[],
    )


def probe_access_request_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("access-request-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def access_request_threshold_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def access_request_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61594.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61594.0:
            break
        spent += amount
        accepted += 1
    return accepted
