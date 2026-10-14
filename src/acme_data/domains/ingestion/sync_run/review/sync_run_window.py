"""Sync run windows: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SyncRunWindowStatus(StrEnum):
    """Where a sync run window is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SyncRunWindow:
    """The record of a sync run window and its current status."""

    code: str
    label: str
    ratio: float
    minimum: float
    feature_name: str
    null_ratio: float
    reviewer: str
    currency: str
    model_id: str
    region: str
    pinned: bool
    status: SyncRunWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunWindowStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SyncRunWindowStatus) -> bool:
        match self.status:
            case SyncRunWindowStatus.IDLE:
                match next_:
                    case SyncRunWindowStatus.DRAINING | SyncRunWindowStatus.STOPPED:
                        return True
                return False
            case SyncRunWindowStatus.WARMING:
                match next_:
                    case SyncRunWindowStatus.DRAINING | SyncRunWindowStatus.STOPPED:
                        return True
                return False
            case SyncRunWindowStatus.READY:
                match next_:
                    case SyncRunWindowStatus.DRAINING | SyncRunWindowStatus.STOPPED:
                        return True
                return False
            case SyncRunWindowStatus.DRAINING:
                return next_ == SyncRunWindowStatus.STOPPED
        return False

    def move_to(self, next_: SyncRunWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_volume(self) -> float:
        return round(self.ratio + self.minimum, 2)

    def copy(self) -> SyncRunWindow:
        return SyncRunWindow(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            minimum=self.minimum,
            feature_name=self.feature_name,
            null_ratio=self.null_ratio,
            reviewer=self.reviewer,
            currency=self.currency,
            model_id=self.model_id,
            region=self.region,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_sync_run_window(code: str, label: str) -> SyncRunWindow:
    """Starts a sync run window in status idle."""
    return SyncRunWindow(
        code=code,
        label=label,
        ratio=0.0,
        minimum=0.0,
        feature_name="",
        null_ratio=0.0,
        reviewer="",
        currency="",
        model_id="",
        region="",
        pinned=False,
        status=SyncRunWindowStatus.IDLE,
    )


class SyncRunWindowRule(Protocol):
    """A rule a sync run window must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunWindow) -> list[str]: ...


@dataclass
class SyncRunWindowRequiredReviewerRule:
    message: str

    def check(self, item: SyncRunWindow) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunWindowMinimumRangeRule:
    min: float
    max: float

    def check(self, item: SyncRunWindow) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class SyncRunWindowRequiredFeatureNameRule:
    message: str

    def check(self, item: SyncRunWindow) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunWindowCodePrefixRule:
    prefix: str

    def check(self, item: SyncRunWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SyncRunWindowValidator:
    """Runs every rule of a sync run window."""

    rules: list[SyncRunWindowRule]

    def validate(self, item: SyncRunWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SyncRunWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_window_validator() -> SyncRunWindowValidator:
    return SyncRunWindowValidator(
        rules=[SyncRunWindowRequiredReviewerRule(message="sync run window needs a value"), SyncRunWindowMinimumRangeRule(min=6.0, max=227.2), SyncRunWindowRequiredFeatureNameRule(message="sync run window needs an entry"), SyncRunWindowCodePrefixRule(prefix="REF")],
    )


class SyncRunWindowStore(Protocol):
    """Keeps sync run windows by code."""

    def find(self, code: str) -> SyncRunWindow | None: ...

    def save(self, item: SyncRunWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunWindow]: ...


@dataclass
class MemorySyncRunWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunWindow]
    order: list[str]

    def find(self, code: str) -> SyncRunWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunWindow) -> None:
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

    def list(self) -> list[SyncRunWindow]:
        out: list[SyncRunWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_window_store() -> SyncRunWindowStore:
    return MemorySyncRunWindowStore(items={}, order=[])


@dataclass
class CachedSyncRunWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunWindowStore
    entries: dict[str, SyncRunWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunWindow]:
        return self.inner.list()


def new_cached_sync_run_window_store(inner: MemorySyncRunWindowStore, ttl: int, clock: Clock) -> SyncRunWindowStore:
    return CachedSyncRunWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunWindowQuery:
    """Selects sync run windows. Empty fields match all."""

    region: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunWindow) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunWindow]) -> list[SyncRunWindow]:
        matched: list[SyncRunWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_windows(store: SyncRunWindowStore, query: SyncRunWindowQuery) -> list[SyncRunWindow]:
    return query.apply(store.list())


@dataclass
class SyncRunWindowView:
    """How screens and exports show a sync run window."""

    code: str
    label: str
    ratio_text: str
    minimum: str
    feature_name: str
    null_ratio_text: str
    reviewer_text: str
    currency: str
    model_id: str
    region: str
    pinned: str
    status_label: str


def to_sync_run_window_view(item: SyncRunWindow) -> SyncRunWindowView:
    return SyncRunWindowView(
        code=item.code,
        label=item.label,
        ratio_text=format(item.ratio, ".2f"),
        minimum=format(item.minimum, ".2f"),
        feature_name=item.feature_name,
        null_ratio_text=format(item.null_ratio, ".2f"),
        reviewer_text=item.reviewer,
        currency=item.currency,
        model_id=item.model_id,
        region=item.region,
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_sync_run_window_views(items: list[SyncRunWindow]) -> list[SyncRunWindowView]:
    views: list[SyncRunWindowView] = []
    for item in items:
        views.append(to_sync_run_window_view(item))
    return views


def sum_sync_run_window_view(view: SyncRunWindowView) -> float:
    parsed_ratio = float(view.ratio_text)
    parsed_minimum = float(view.minimum)
    parsed_null_ratio = float(view.null_ratio_text)
    return parsed_ratio + parsed_minimum + parsed_null_ratio


@dataclass
class SyncRunWindowWorkflow:
    """Moves sync run windows through their life cycle and keeps a journal of what it did."""

    store: SyncRunWindowStore
    validator: SyncRunWindowValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run window {code} not found")
        self.validator.require_valid(item)
        item.move_to(SyncRunWindowStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SyncRunWindowStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_sync_run_window_workflow(store: SyncRunWindowStore, clock: Clock) -> SyncRunWindowWorkflow:
    return SyncRunWindowWorkflow(
        store=store,
        validator=default_sync_run_window_validator(),
        clock=clock,
        journal=[],
    )


def probe_sync_run_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("sync-run-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def sync_run_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 67845.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 67845.0:
            break
        spent += amount
        accepted += 1
    return accepted
