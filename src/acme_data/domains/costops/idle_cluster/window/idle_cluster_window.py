"""Idle cluster windows: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.notice.warehouse_credit_entry import WarehouseCreditEntry
from acme_data.domains.costops.warehouse_credit.notice.warehouse_credit_notice import warehouse_credit_notice_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IdleClusterWindowStatus(StrEnum):
    """Where a idle cluster window is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class IdleClusterWindow:
    """One idle cluster window, with what the planners need to act on it."""

    code: str
    label: str
    ratio: float
    created_at: int
    margin: float
    external_ref: str
    row_count: int
    duration_minutes: int
    retries: int
    expires_at: int
    status: IdleClusterWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterWindowStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterWindowStatus) -> bool:
        match self.status:
            case IdleClusterWindowStatus.DRAFT:
                match next_:
                    case IdleClusterWindowStatus.PENDING | IdleClusterWindowStatus.ACTIVE:
                        return True
                return False
            case IdleClusterWindowStatus.PENDING:
                return next_ == IdleClusterWindowStatus.CLOSED
            case IdleClusterWindowStatus.ACTIVE:
                match next_:
                    case IdleClusterWindowStatus.SUSPENDED | IdleClusterWindowStatus.CLOSED:
                        return True
                return False
            case IdleClusterWindowStatus.SUSPENDED:
                match next_:
                    case IdleClusterWindowStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_exposure(self) -> float:
        return round(float(self.retries) + self.ratio, 2)

    def copy(self) -> IdleClusterWindow:
        return IdleClusterWindow(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            created_at=self.created_at,
            margin=self.margin,
            external_ref=self.external_ref,
            row_count=self.row_count,
            duration_minutes=self.duration_minutes,
            retries=self.retries,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_idle_cluster_window(code: str, label: str) -> IdleClusterWindow:
    """Starts a idle cluster window in status draft."""
    return IdleClusterWindow(
        code=code,
        label=label,
        ratio=0.0,
        created_at=0,
        margin=0.0,
        external_ref="",
        row_count=0,
        duration_minutes=0,
        retries=0,
        expires_at=0,
        status=IdleClusterWindowStatus.DRAFT,
    )


class IdleClusterWindowRule(Protocol):
    """A rule a idle cluster window must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterWindow) -> list[str]: ...


@dataclass
class IdleClusterWindowCodeLengthRule:
    max_length: int

    def check(self, item: IdleClusterWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterWindowAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: IdleClusterWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is out of range"]
        return []


@dataclass
class IdleClusterWindowRequiredExternalRefRule:
    message: str

    def check(self, item: IdleClusterWindow) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterWindowRatioRangeRule:
    min: float
    max: float

    def check(self, item: IdleClusterWindow) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterWindowLabelLengthRule:
    max_length: int

    def check(self, item: IdleClusterWindow) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterWindowValidator:
    """Runs every rule of a idle cluster window."""

    rules: list[IdleClusterWindowRule]

    def validate(self, item: IdleClusterWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IdleClusterWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_window_validator() -> IdleClusterWindowValidator:
    return IdleClusterWindowValidator(
        rules=[IdleClusterWindowCodeLengthRule(max_length=3600), IdleClusterWindowAllowedExternalRefRule(allowed=["global"]), IdleClusterWindowRequiredExternalRefRule(message="idle cluster window needs this field"), IdleClusterWindowRatioRangeRule(min=9.2, max=3059.2), IdleClusterWindowLabelLengthRule(max_length=120)],
    )


class IdleClusterWindowStore(Protocol):
    """Keeps idle cluster windows by code."""

    def find(self, code: str) -> IdleClusterWindow | None: ...

    def save(self, item: IdleClusterWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterWindow]: ...


@dataclass
class MemoryIdleClusterWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterWindow]
    order: list[str]

    def find(self, code: str) -> IdleClusterWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterWindow) -> None:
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

    def list(self) -> list[IdleClusterWindow]:
        out: list[IdleClusterWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_window_store() -> IdleClusterWindowStore:
    return MemoryIdleClusterWindowStore(items={}, order=[])


@dataclass
class CachedIdleClusterWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterWindowStore
    entries: dict[str, IdleClusterWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterWindow]:
        return self.inner.list()


def new_cached_idle_cluster_window_store(
    inner: MemoryIdleClusterWindowStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterWindowStore:
    return CachedIdleClusterWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IdleClusterWindowQuery:
    """Selects idle cluster windows. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterWindow) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterWindow]) -> list[IdleClusterWindow]:
        matched: list[IdleClusterWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_windows(
    store: IdleClusterWindowStore,
    query: IdleClusterWindowQuery,
) -> list[IdleClusterWindow]:
    return query.apply(store.list())


@dataclass
class IdleClusterWindowReport:
    """Totals of idle cluster windows by label."""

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


def build_idle_cluster_window_report(
    title: str,
    items: list[IdleClusterWindow],
    clock: Clock,
) -> IdleClusterWindowReport:
    groups: dict[str, list[IdleClusterWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IdleClusterWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return IdleClusterWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IdleClusterWindowService:
    """Moves idle cluster windows through their life cycle and keeps a journal of what it did."""

    store: IdleClusterWindowStore
    validator: IdleClusterWindowValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster window {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterWindowStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterWindowStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_idle_cluster_window_service(store: IdleClusterWindowStore, clock: Clock) -> IdleClusterWindowService:
    return IdleClusterWindowService(
        store=store,
        validator=default_idle_cluster_window_validator(),
        clock=clock,
        journal=[],
    )


def merge_idle_cluster_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def idle_cluster_window_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_idle_cluster_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_idle_cluster_window_code(code: str) -> str:
    """Puts a idle cluster window code in its canonical ICW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ICW-"):
        return clean
    return f"ICW-{clean.replace(' ', '-')}"


def summarize_warehouse_credit_entries_for_window(items: list[WarehouseCreditEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_idle_cluster_windows_from_entry(items: list[WarehouseCreditEntry]) -> list[IdleClusterWindow]:
    out: list[IdleClusterWindow] = []
    for item in items:
        derived = new_idle_cluster_window(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def derive_idle_cluster_window(item: IdleClusterWindow) -> float:
    return warehouse_credit_notice_weight(9, True)
