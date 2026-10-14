"""Adaptive query cost batches: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveQueryCostBatchStatus(StrEnum):
    """Where a adaptive query cost batch is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveQueryCostBatch:
    """A adaptive query cost batch as the query cost team keeps it."""

    code: str
    label: str
    ceiling: float
    limit: int
    region: str
    pinned: bool
    status: AdaptiveQueryCostBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveQueryCostBatchStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveQueryCostBatchStatus) -> bool:
        match self.status:
            case AdaptiveQueryCostBatchStatus.PLANNED:
                return next_ == AdaptiveQueryCostBatchStatus.COMPLETED
            case AdaptiveQueryCostBatchStatus.SCHEDULED:
                return next_ == AdaptiveQueryCostBatchStatus.IN_PROGRESS
            case AdaptiveQueryCostBatchStatus.IN_PROGRESS:
                match next_:
                    case AdaptiveQueryCostBatchStatus.COMPLETED | AdaptiveQueryCostBatchStatus.CANCELLED:
                        return True
                return False
            case AdaptiveQueryCostBatchStatus.COMPLETED:
                return next_ == AdaptiveQueryCostBatchStatus.CANCELLED
        return False

    def move_to(self, next_: AdaptiveQueryCostBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive query cost batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'adaptive query cost batch'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.limit) * self.ceiling, 2)

    def copy(self) -> AdaptiveQueryCostBatch:
        return AdaptiveQueryCostBatch(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            limit=self.limit,
            region=self.region,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_adaptive_query_cost_batch(code: str, label: str) -> AdaptiveQueryCostBatch:
    """Starts a adaptive query cost batch in status planned."""
    return AdaptiveQueryCostBatch(
        code=code,
        label=label,
        ceiling=0.0,
        limit=0,
        region="",
        pinned=False,
        status=AdaptiveQueryCostBatchStatus.PLANNED,
    )


class AdaptiveQueryCostBatchRule(Protocol):
    """A rule a adaptive query cost batch must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveQueryCostBatch) -> list[str]: ...


@dataclass
class AdaptiveQueryCostBatchCeilingRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveQueryCostBatch) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveQueryCostBatchLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveQueryCostBatch) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveQueryCostBatchRequiredRegionRule:
    message: str

    def check(self, item: AdaptiveQueryCostBatch) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveQueryCostBatchRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveQueryCostBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveQueryCostBatchLimitRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveQueryCostBatch) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveQueryCostBatchRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveQueryCostBatch) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveQueryCostBatchValidator:
    """Runs every rule of a adaptive query cost batch."""

    rules: list[AdaptiveQueryCostBatchRule]

    def validate(self, item: AdaptiveQueryCostBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveQueryCostBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveQueryCostBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_query_cost_batch_validator() -> AdaptiveQueryCostBatchValidator:
    return AdaptiveQueryCostBatchValidator(
        rules=[AdaptiveQueryCostBatchCeilingRangeRule(min=9.5, max=3388.7), AdaptiveQueryCostBatchLabelLengthRule(max_length=80), AdaptiveQueryCostBatchRequiredRegionRule(message="adaptive query cost batch needs this field"), AdaptiveQueryCostBatchRequiredCodeRule(message="adaptive query cost batch needs this field"), AdaptiveQueryCostBatchLimitRangeRule(min=1000, max=86400), AdaptiveQueryCostBatchRequiredLabelRule(message="adaptive query cost batch needs a value")],
    )


class AdaptiveQueryCostBatchStore(Protocol):
    """Keeps adaptive query cost batches by code."""

    def find(self, code: str) -> AdaptiveQueryCostBatch | None: ...

    def save(self, item: AdaptiveQueryCostBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveQueryCostBatch]: ...


@dataclass
class MemoryAdaptiveQueryCostBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveQueryCostBatch]
    order: list[str]

    def find(self, code: str) -> AdaptiveQueryCostBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveQueryCostBatch) -> None:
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

    def list(self) -> list[AdaptiveQueryCostBatch]:
        out: list[AdaptiveQueryCostBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_query_cost_batch_store() -> AdaptiveQueryCostBatchStore:
    return MemoryAdaptiveQueryCostBatchStore(items={}, order=[])


@dataclass
class CachedAdaptiveQueryCostBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveQueryCostBatchStore
    entries: dict[str, AdaptiveQueryCostBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveQueryCostBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveQueryCostBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveQueryCostBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveQueryCostBatch]:
        return self.inner.list()


def new_cached_adaptive_query_cost_batch_store(
    inner: MemoryAdaptiveQueryCostBatchStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveQueryCostBatchStore:
    return CachedAdaptiveQueryCostBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveQueryCostBatchQuery:
    """Selects adaptive query cost batches. Empty fields match all."""

    region: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveQueryCostBatch) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveQueryCostBatch]) -> list[AdaptiveQueryCostBatch]:
        matched: list[AdaptiveQueryCostBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_query_cost_batches(
    store: AdaptiveQueryCostBatchStore,
    query: AdaptiveQueryCostBatchQuery,
) -> list[AdaptiveQueryCostBatch]:
    return query.apply(store.list())


@dataclass
class AdaptiveQueryCostBatchView:
    """How screens and exports show a adaptive query cost batch."""

    code: str
    label: str
    ceiling: str
    limit_text: str
    region: str
    pinned_text: str
    status_label: str


def to_adaptive_query_cost_batch_view(item: AdaptiveQueryCostBatch) -> AdaptiveQueryCostBatchView:
    return AdaptiveQueryCostBatchView(
        code=truncate(item.code, 120),
        label=item.label,
        ceiling=format(item.ceiling, ".2f"),
        limit_text=str(item.limit),
        region=item.region,
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_query_cost_batch_views(items: list[AdaptiveQueryCostBatch]) -> list[AdaptiveQueryCostBatchView]:
    views: list[AdaptiveQueryCostBatchView] = []
    for item in items:
        views.append(to_adaptive_query_cost_batch_view(item))
    return views


def sum_adaptive_query_cost_batch_view(view: AdaptiveQueryCostBatchView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_limit = int(view.limit_text)
    return parsed_ceiling + float(parsed_limit)


@dataclass
class AdaptiveQueryCostBatchReport:
    """Totals of adaptive query cost batches by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_adaptive_query_cost_batch_report(
    title: str,
    items: list[AdaptiveQueryCostBatch],
    clock: Clock,
) -> AdaptiveQueryCostBatchReport:
    groups: dict[str, list[AdaptiveQueryCostBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveQueryCostBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return AdaptiveQueryCostBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveQueryCostBatchDesk:
    """Moves adaptive query cost batches through their life cycle and keeps a journal of what it did."""

    store: AdaptiveQueryCostBatchStore
    validator: AdaptiveQueryCostBatchValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive query cost batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveQueryCostBatchStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive query cost batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveQueryCostBatchStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_adaptive_query_cost_batch_desk(
    store: AdaptiveQueryCostBatchStore,
    clock: Clock,
) -> AdaptiveQueryCostBatchDesk:
    return AdaptiveQueryCostBatchDesk(
        store=store,
        validator=default_adaptive_query_cost_batch_validator(),
        clock=clock,
        journal=[],
    )


def normalize_adaptive_query_cost_batch_code(code: str) -> str:
    """Puts a adaptive query cost batch code in its canonical AQCB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AQCB-"):
        return clean
    return f"AQCB-{clean.replace(' ', '-')}"


def adaptive_query_cost_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def probe_adaptive_query_cost_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-query-cost-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
