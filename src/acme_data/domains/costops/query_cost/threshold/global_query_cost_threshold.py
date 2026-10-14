"""Global query cost thresholds: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalQueryCostThresholdStatus(StrEnum):
    """Where a global query cost threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalQueryCostThreshold:
    """A global query cost threshold as the query cost team keeps it."""

    code: str
    title: str
    weight: float
    budget: float
    checksum: str
    capacity: int
    status: GlobalQueryCostThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalQueryCostThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalQueryCostThresholdStatus) -> bool:
        match self.status:
            case GlobalQueryCostThresholdStatus.NEW:
                match next_:
                    case GlobalQueryCostThresholdStatus.FAILED:
                        return True
                return False
            case GlobalQueryCostThresholdStatus.QUEUED:
                return next_ == GlobalQueryCostThresholdStatus.DONE
            case GlobalQueryCostThresholdStatus.RUNNING:
                match next_:
                    case GlobalQueryCostThresholdStatus.FAILED:
                        return True
                return False
            case GlobalQueryCostThresholdStatus.DONE:
                match next_:
                    case GlobalQueryCostThresholdStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalQueryCostThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global query cost threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_volume(self) -> float:
        return round(self.budget - self.weight, 2)

    def copy(self) -> GlobalQueryCostThreshold:
        return GlobalQueryCostThreshold(
            code=self.code,
            title=self.title,
            weight=self.weight,
            budget=self.budget,
            checksum=self.checksum,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_query_cost_threshold(code: str, title: str) -> GlobalQueryCostThreshold:
    """Starts a global query cost threshold in status new."""
    return GlobalQueryCostThreshold(
        code=code,
        title=title,
        weight=0.0,
        budget=0.0,
        checksum="",
        capacity=0,
        status=GlobalQueryCostThresholdStatus.NEW,
    )


class GlobalQueryCostThresholdRule(Protocol):
    """A rule a global query cost threshold must pass. Check returns its problems, or none."""

    def check(self, item: GlobalQueryCostThreshold) -> list[str]: ...


@dataclass
class GlobalQueryCostThresholdCodeLengthRule:
    max_length: int

    def check(self, item: GlobalQueryCostThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalQueryCostThresholdChecksumLengthRule:
    max_length: int

    def check(self, item: GlobalQueryCostThreshold) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalQueryCostThresholdRequiredChecksumRule:
    message: str

    def check(self, item: GlobalQueryCostThreshold) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalQueryCostThresholdRequiredTitleRule:
    message: str

    def check(self, item: GlobalQueryCostThreshold) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalQueryCostThresholdValidator:
    """Runs every rule of a global query cost threshold."""

    rules: list[GlobalQueryCostThresholdRule]

    def validate(self, item: GlobalQueryCostThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalQueryCostThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalQueryCostThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_query_cost_threshold_validator() -> GlobalQueryCostThresholdValidator:
    return GlobalQueryCostThresholdValidator(
        rules=[GlobalQueryCostThresholdCodeLengthRule(max_length=32), GlobalQueryCostThresholdChecksumLengthRule(max_length=16), GlobalQueryCostThresholdRequiredChecksumRule(message="global query cost threshold needs an entry"), GlobalQueryCostThresholdRequiredTitleRule(message="global query cost threshold needs a value")],
    )


class GlobalQueryCostThresholdStore(Protocol):
    """Keeps global query cost thresholds by code."""

    def find(self, code: str) -> GlobalQueryCostThreshold | None: ...

    def save(self, item: GlobalQueryCostThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalQueryCostThreshold]: ...


@dataclass
class MemoryGlobalQueryCostThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalQueryCostThreshold]
    order: list[str]

    def find(self, code: str) -> GlobalQueryCostThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalQueryCostThreshold) -> None:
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

    def list(self) -> list[GlobalQueryCostThreshold]:
        out: list[GlobalQueryCostThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_query_cost_threshold_store() -> GlobalQueryCostThresholdStore:
    return MemoryGlobalQueryCostThresholdStore(items={}, order=[])


@dataclass
class CachedGlobalQueryCostThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalQueryCostThresholdStore
    entries: dict[str, GlobalQueryCostThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalQueryCostThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalQueryCostThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalQueryCostThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalQueryCostThreshold]:
        return self.inner.list()


def new_cached_global_query_cost_threshold_store(
    inner: MemoryGlobalQueryCostThresholdStore,
    ttl: int,
    clock: Clock,
) -> GlobalQueryCostThresholdStore:
    return CachedGlobalQueryCostThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalQueryCostThresholdQuery:
    """Selects global query cost thresholds. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalQueryCostThreshold) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalQueryCostThreshold]) -> list[GlobalQueryCostThreshold]:
        matched: list[GlobalQueryCostThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_query_cost_thresholds(
    store: GlobalQueryCostThresholdStore,
    query: GlobalQueryCostThresholdQuery,
) -> list[GlobalQueryCostThreshold]:
    return query.apply(store.list())


@dataclass
class GlobalQueryCostThresholdView:
    """How screens and exports show a global query cost threshold."""

    code: str
    title: str
    weight: str
    budget: str
    checksum_text: str
    capacity: str
    status_label: str


def to_global_query_cost_threshold_view(item: GlobalQueryCostThreshold) -> GlobalQueryCostThresholdView:
    return GlobalQueryCostThresholdView(
        code=item.code,
        title=item.title,
        weight=format(item.weight, ".2f"),
        budget=format(item.budget, ".2f"),
        checksum_text=item.checksum,
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_global_query_cost_threshold_views(
    items: list[GlobalQueryCostThreshold],
) -> list[GlobalQueryCostThresholdView]:
    views: list[GlobalQueryCostThresholdView] = []
    for item in items:
        views.append(to_global_query_cost_threshold_view(item))
    return views


def sum_global_query_cost_threshold_view(view: GlobalQueryCostThresholdView) -> float:
    parsed_weight = float(view.weight)
    parsed_budget = float(view.budget)
    parsed_capacity = int(view.capacity)
    return parsed_weight + parsed_budget + float(parsed_capacity)


@dataclass
class GlobalQueryCostThresholdReport:
    """Totals of global query cost thresholds by title."""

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


def build_global_query_cost_threshold_report(
    title: str,
    items: list[GlobalQueryCostThreshold],
    clock: Clock,
) -> GlobalQueryCostThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return GlobalQueryCostThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_global_query_cost_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-query-cost-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_global_query_cost_threshold_code(code: str) -> str:
    """Puts a global query cost threshold code in its canonical GQCT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GQCT-"):
        return clean
    return f"GQCT-{clean.replace(' ', '-')}"


def global_query_cost_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
