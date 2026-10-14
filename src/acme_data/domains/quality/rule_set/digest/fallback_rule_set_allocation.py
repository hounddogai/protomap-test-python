"""Fallback rule set allocations: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackRuleSetAllocationStatus(StrEnum):
    """Where a fallback rule set allocation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackRuleSetAllocation:
    """One fallback rule set allocation, with what the planners need to act on it."""

    code: str
    label: str
    score: float
    batch_size: int
    source: str
    status: FallbackRuleSetAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackRuleSetAllocationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackRuleSetAllocationStatus) -> bool:
        match self.status:
            case FallbackRuleSetAllocationStatus.NEW:
                match next_:
                    case FallbackRuleSetAllocationStatus.QUEUED | FallbackRuleSetAllocationStatus.DONE:
                        return True
                return False
            case FallbackRuleSetAllocationStatus.QUEUED:
                return next_ == FallbackRuleSetAllocationStatus.DONE
            case FallbackRuleSetAllocationStatus.RUNNING:
                return next_ == FallbackRuleSetAllocationStatus.DONE
            case FallbackRuleSetAllocationStatus.DONE:
                return next_ == FallbackRuleSetAllocationStatus.FAILED
        return False

    def move_to(self, next_: FallbackRuleSetAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback rule set allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'fallback rule set allocation'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.batch_size) - self.score, 2)

    def copy(self) -> FallbackRuleSetAllocation:
        return FallbackRuleSetAllocation(
            code=self.code,
            label=self.label,
            score=self.score,
            batch_size=self.batch_size,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_fallback_rule_set_allocation(code: str, label: str) -> FallbackRuleSetAllocation:
    """Starts a fallback rule set allocation in status new."""
    return FallbackRuleSetAllocation(
        code=code,
        label=label,
        score=0.0,
        batch_size=0,
        source="",
        status=FallbackRuleSetAllocationStatus.NEW,
    )


class FallbackRuleSetAllocationRule(Protocol):
    """A rule a fallback rule set allocation must pass. Check returns its problems, or none."""

    def check(self, item: FallbackRuleSetAllocation) -> list[str]: ...


@dataclass
class FallbackRuleSetAllocationRequiredLabelRule:
    message: str

    def check(self, item: FallbackRuleSetAllocation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackRuleSetAllocationCodePrefixRule:
    prefix: str

    def check(self, item: FallbackRuleSetAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackRuleSetAllocationRequiredSourceRule:
    message: str

    def check(self, item: FallbackRuleSetAllocation) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackRuleSetAllocationBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: FallbackRuleSetAllocation) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class FallbackRuleSetAllocationValidator:
    """Runs every rule of a fallback rule set allocation."""

    rules: list[FallbackRuleSetAllocationRule]

    def validate(self, item: FallbackRuleSetAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackRuleSetAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackRuleSetAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_rule_set_allocation_validator() -> FallbackRuleSetAllocationValidator:
    return FallbackRuleSetAllocationValidator(
        rules=[FallbackRuleSetAllocationRequiredLabelRule(message="fallback rule set allocation needs an entry"), FallbackRuleSetAllocationCodePrefixRule(prefix="X"), FallbackRuleSetAllocationRequiredSourceRule(message="fallback rule set allocation needs this field"), FallbackRuleSetAllocationBatchSizeRangeRule(min=16, max=86400)],
    )


class FallbackRuleSetAllocationStore(Protocol):
    """Keeps fallback rule set allocations by code."""

    def find(self, code: str) -> FallbackRuleSetAllocation | None: ...

    def save(self, item: FallbackRuleSetAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackRuleSetAllocation]: ...


@dataclass
class MemoryFallbackRuleSetAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackRuleSetAllocation]
    order: list[str]

    def find(self, code: str) -> FallbackRuleSetAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackRuleSetAllocation) -> None:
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

    def list(self) -> list[FallbackRuleSetAllocation]:
        out: list[FallbackRuleSetAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_rule_set_allocation_store() -> FallbackRuleSetAllocationStore:
    return MemoryFallbackRuleSetAllocationStore(items={}, order=[])


@dataclass
class CachedFallbackRuleSetAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackRuleSetAllocationStore
    entries: dict[str, FallbackRuleSetAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackRuleSetAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackRuleSetAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackRuleSetAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackRuleSetAllocation]:
        return self.inner.list()


def new_cached_fallback_rule_set_allocation_store(
    inner: MemoryFallbackRuleSetAllocationStore,
    ttl: int,
    clock: Clock,
) -> FallbackRuleSetAllocationStore:
    return CachedFallbackRuleSetAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackRuleSetAllocationQuery:
    """Selects fallback rule set allocations. Empty fields match all."""

    source: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackRuleSetAllocation) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackRuleSetAllocation]) -> list[FallbackRuleSetAllocation]:
        matched: list[FallbackRuleSetAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_rule_set_allocations(
    store: FallbackRuleSetAllocationStore,
    query: FallbackRuleSetAllocationQuery,
) -> list[FallbackRuleSetAllocation]:
    return query.apply(store.list())


@dataclass
class FallbackRuleSetAllocationView:
    """How screens and exports show a fallback rule set allocation."""

    code_text: str
    label: str
    score: str
    batch_size_text: str
    source_text: str
    status_label: str


def to_fallback_rule_set_allocation_view(item: FallbackRuleSetAllocation) -> FallbackRuleSetAllocationView:
    return FallbackRuleSetAllocationView(
        code_text=truncate(item.code, 64),
        label=item.label,
        score=format(item.score, ".2f"),
        batch_size_text=str(item.batch_size),
        source_text=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_rule_set_allocation_views(
    items: list[FallbackRuleSetAllocation],
) -> list[FallbackRuleSetAllocationView]:
    views: list[FallbackRuleSetAllocationView] = []
    for item in items:
        views.append(to_fallback_rule_set_allocation_view(item))
    return views


def sum_fallback_rule_set_allocation_view(view: FallbackRuleSetAllocationView) -> float:
    parsed_score = float(view.score)
    parsed_batch_size = int(view.batch_size_text)
    return parsed_score + float(parsed_batch_size)


@dataclass
class FallbackRuleSetAllocationReport:
    """Totals of fallback rule set allocations by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_fallback_rule_set_allocation_report(
    title: str,
    items: list[FallbackRuleSetAllocation],
    clock: Clock,
) -> FallbackRuleSetAllocationReport:
    groups: dict[str, list[FallbackRuleSetAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackRuleSetAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return FallbackRuleSetAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_rule_set_allocation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_fallback_rule_set_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-rule-set-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_fallback_rule_set_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_rule_set_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
