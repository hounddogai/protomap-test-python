"""View tiers: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ViewTierStatus(StrEnum):
    """Where a view tier is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ViewTier:
    """One view tier, with what the planners need to act on it."""

    code: str
    name: str
    batch_size: int
    threshold: float
    external_ref: str
    status: ViewTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewTierStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ViewTierStatus) -> bool:
        match self.status:
            case ViewTierStatus.NEW:
                match next_:
                    case ViewTierStatus.QUEUED:
                        return True
                return False
            case ViewTierStatus.QUEUED:
                match next_:
                    case ViewTierStatus.RUNNING | ViewTierStatus.DONE:
                        return True
                return False
            case ViewTierStatus.RUNNING:
                match next_:
                    case ViewTierStatus.DONE | ViewTierStatus.FAILED:
                        return True
                return False
            case ViewTierStatus.DONE:
                return next_ == ViewTierStatus.FAILED
        return False

    def move_to(self, next_: ViewTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'view tier'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.threshold - float(self.batch_size), 2)

    def copy(self) -> ViewTier:
        return ViewTier(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            threshold=self.threshold,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_view_tier(code: str, name: str) -> ViewTier:
    """Starts a view tier in status new."""
    return ViewTier(code=code, name=name, batch_size=0, threshold=0.0, external_ref="", status=ViewTierStatus.NEW)


class ViewTierRule(Protocol):
    """A rule a view tier must pass. Check returns its problems, or none."""

    def check(self, item: ViewTier) -> list[str]: ...


@dataclass
class ViewTierThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ViewTier) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ViewTierRequiredCodeRule:
    message: str

    def check(self, item: ViewTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewTierCodeLengthRule:
    max_length: int

    def check(self, item: ViewTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewTierBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ViewTier) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ViewTierValidator:
    """Runs every rule of a view tier."""

    rules: list[ViewTierRule]

    def validate(self, item: ViewTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ViewTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_tier_validator() -> ViewTierValidator:
    return ViewTierValidator(
        rules=[ViewTierThresholdRangeRule(min=5.7, max=2826.2), ViewTierRequiredCodeRule(message="view tier needs an entry"), ViewTierCodeLengthRule(max_length=86400), ViewTierBatchSizeRangeRule(min=1000, max=3600)],
    )


class ViewTierStore(Protocol):
    """Keeps view tiers by code."""

    def find(self, code: str) -> ViewTier | None: ...

    def save(self, item: ViewTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewTier]: ...


@dataclass
class MemoryViewTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewTier]
    order: list[str]

    def find(self, code: str) -> ViewTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewTier) -> None:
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

    def list(self) -> list[ViewTier]:
        out: list[ViewTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_tier_store() -> ViewTierStore:
    return MemoryViewTierStore(items={}, order=[])


@dataclass
class CachedViewTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewTierStore
    entries: dict[str, ViewTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewTier]:
        return self.inner.list()


def new_cached_view_tier_store(inner: MemoryViewTierStore, ttl: int, clock: Clock) -> ViewTierStore:
    return CachedViewTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewTierQuery:
    """Selects view tiers. Empty fields match all."""

    name: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: ViewTier) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewTier]) -> list[ViewTier]:
        matched: list[ViewTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_tiers(store: ViewTierStore, query: ViewTierQuery) -> list[ViewTier]:
    return query.apply(store.list())


@dataclass
class ViewTierView:
    """How screens and exports show a view tier."""

    code: str
    name: str
    batch_size: str
    threshold: str
    external_ref: str
    status_label: str


def to_view_tier_view(item: ViewTier) -> ViewTierView:
    return ViewTierView(
        code=item.code,
        name=item.name,
        batch_size=str(item.batch_size),
        threshold=format(item.threshold, ".2f"),
        external_ref=truncate(item.external_ref, 120),
        status_label=f"{item.status}".upper(),
    )


def to_view_tier_views(items: list[ViewTier]) -> list[ViewTierView]:
    views: list[ViewTierView] = []
    for item in items:
        views.append(to_view_tier_view(item))
    return views


def sum_view_tier_view(view: ViewTierView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_threshold = float(view.threshold)
    return float(parsed_batch_size) + parsed_threshold


@dataclass
class ViewTierReport:
    """Totals of view tiers by name."""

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


def build_view_tier_report(title: str, items: list[ViewTier], clock: Clock) -> ViewTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ViewTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ViewTierWorkflow:
    """Moves view tiers through their life cycle and keeps a journal of what it did."""

    store: ViewTierStore
    validator: ViewTierValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(ViewTierStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ViewTierStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_view_tier_workflow(store: ViewTierStore, clock: Clock) -> ViewTierWorkflow:
    return ViewTierWorkflow(store=store, validator=default_view_tier_validator(), clock=clock, journal=[])


def view_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_view_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("view-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def view_tier_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
