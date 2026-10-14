"""Adaptive throttle summaries: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveThrottleSummaryStatus(StrEnum):
    """Where a adaptive throttle summary is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveThrottleSummary:
    """A adaptive throttle summary. Its code is unique within a tenant."""

    code: str
    name: str
    pinned: bool
    capacity: int
    dataset_id: str
    budget: float
    status: AdaptiveThrottleSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveThrottleSummaryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveThrottleSummaryStatus) -> bool:
        match self.status:
            case AdaptiveThrottleSummaryStatus.NEW:
                return next_ == AdaptiveThrottleSummaryStatus.DONE or next_ == AdaptiveThrottleSummaryStatus.FAILED
            case AdaptiveThrottleSummaryStatus.QUEUED:
                return next_ == AdaptiveThrottleSummaryStatus.FAILED
            case AdaptiveThrottleSummaryStatus.RUNNING:
                return next_ == AdaptiveThrottleSummaryStatus.DONE
            case AdaptiveThrottleSummaryStatus.DONE:
                match next_:
                    case AdaptiveThrottleSummaryStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveThrottleSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive throttle summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive throttle summary'} {self.code}"

    def net_value(self) -> float:
        return round(self.budget * float(self.capacity), 2)

    def copy(self) -> AdaptiveThrottleSummary:
        return AdaptiveThrottleSummary(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            capacity=self.capacity,
            dataset_id=self.dataset_id,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_throttle_summary(code: str, name: str) -> AdaptiveThrottleSummary:
    """Starts a adaptive throttle summary in status new."""
    return AdaptiveThrottleSummary(
        code=code,
        name=name,
        pinned=False,
        capacity=0,
        dataset_id="",
        budget=0.0,
        status=AdaptiveThrottleSummaryStatus.NEW,
    )


class AdaptiveThrottleSummaryRule(Protocol):
    """A rule a adaptive throttle summary must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveThrottleSummary) -> list[str]: ...


@dataclass
class AdaptiveThrottleSummaryCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveThrottleSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveThrottleSummaryAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: AdaptiveThrottleSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is duplicated"]
        return []


@dataclass
class AdaptiveThrottleSummaryDatasetIdLengthRule:
    max_length: int

    def check(self, item: AdaptiveThrottleSummary) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveThrottleSummaryNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveThrottleSummary) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveThrottleSummaryCapacityRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveThrottleSummary) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveThrottleSummaryCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveThrottleSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveThrottleSummaryValidator:
    """Runs every rule of a adaptive throttle summary."""

    rules: list[AdaptiveThrottleSummaryRule]

    def validate(self, item: AdaptiveThrottleSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveThrottleSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveThrottleSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_throttle_summary_validator() -> AdaptiveThrottleSummaryValidator:
    return AdaptiveThrottleSummaryValidator(
        rules=[AdaptiveThrottleSummaryCodeLengthRule(max_length=32), AdaptiveThrottleSummaryAllowedDatasetIdRule(allowed=["default"]), AdaptiveThrottleSummaryDatasetIdLengthRule(max_length=32), AdaptiveThrottleSummaryNameLengthRule(max_length=1000), AdaptiveThrottleSummaryCapacityRangeRule(min=80, max=1000), AdaptiveThrottleSummaryCodePrefixRule(prefix="Q")],
    )


class AdaptiveThrottleSummaryStore(Protocol):
    """Keeps adaptive throttle summaries by code."""

    def find(self, code: str) -> AdaptiveThrottleSummary | None: ...

    def save(self, item: AdaptiveThrottleSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveThrottleSummary]: ...


@dataclass
class MemoryAdaptiveThrottleSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveThrottleSummary]
    order: list[str]

    def find(self, code: str) -> AdaptiveThrottleSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveThrottleSummary) -> None:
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

    def list(self) -> list[AdaptiveThrottleSummary]:
        out: list[AdaptiveThrottleSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_throttle_summary_store() -> AdaptiveThrottleSummaryStore:
    return MemoryAdaptiveThrottleSummaryStore(items={}, order=[])


@dataclass
class CachedAdaptiveThrottleSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveThrottleSummaryStore
    entries: dict[str, AdaptiveThrottleSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveThrottleSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveThrottleSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveThrottleSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveThrottleSummary]:
        return self.inner.list()


def new_cached_adaptive_throttle_summary_store(
    inner: MemoryAdaptiveThrottleSummaryStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveThrottleSummaryStore:
    return CachedAdaptiveThrottleSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveThrottleSummaryQuery:
    """Selects adaptive throttle summaries. Empty fields match all."""

    name: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveThrottleSummary) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveThrottleSummary]) -> list[AdaptiveThrottleSummary]:
        matched: list[AdaptiveThrottleSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_throttle_summaries(
    store: AdaptiveThrottleSummaryStore,
    query: AdaptiveThrottleSummaryQuery,
) -> list[AdaptiveThrottleSummary]:
    return query.apply(store.list())


@dataclass
class AdaptiveThrottleSummaryView:
    """How screens and exports show a adaptive throttle summary."""

    code: str
    name: str
    pinned: str
    capacity: str
    dataset_id: str
    budget_text: str
    status_label: str


def to_adaptive_throttle_summary_view(item: AdaptiveThrottleSummary) -> AdaptiveThrottleSummaryView:
    return AdaptiveThrottleSummaryView(
        code=truncate(item.code, 64),
        name=truncate(item.name, 80),
        pinned=f"{item.pinned}",
        capacity=str(item.capacity),
        dataset_id=item.dataset_id,
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_throttle_summary_views(items: list[AdaptiveThrottleSummary]) -> list[AdaptiveThrottleSummaryView]:
    views: list[AdaptiveThrottleSummaryView] = []
    for item in items:
        views.append(to_adaptive_throttle_summary_view(item))
    return views


def sum_adaptive_throttle_summary_view(view: AdaptiveThrottleSummaryView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_budget = float(view.budget_text)
    return float(parsed_capacity) + parsed_budget


@dataclass
class AdaptiveThrottleSummaryReport:
    """Totals of adaptive throttle summaries by name."""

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


def build_adaptive_throttle_summary_report(
    title: str,
    items: list[AdaptiveThrottleSummary],
    clock: Clock,
) -> AdaptiveThrottleSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveThrottleSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveThrottleSummaryCoordinator:
    """Moves adaptive throttle summaries through their life cycle and keeps a journal of what it did."""

    store: AdaptiveThrottleSummaryStore
    validator: AdaptiveThrottleSummaryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive throttle summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveThrottleSummaryStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive throttle summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveThrottleSummaryStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_adaptive_throttle_summary_coordinator(
    store: AdaptiveThrottleSummaryStore,
    clock: Clock,
) -> AdaptiveThrottleSummaryCoordinator:
    return AdaptiveThrottleSummaryCoordinator(
        store=store,
        validator=default_adaptive_throttle_summary_validator(),
        clock=clock,
        journal=[],
    )


def probe_adaptive_throttle_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-throttle-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_adaptive_throttle_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_throttle_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56859.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56859.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_throttle_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
