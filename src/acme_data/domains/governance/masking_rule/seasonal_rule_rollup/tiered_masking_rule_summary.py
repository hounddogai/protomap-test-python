"""Tiered masking rule summaries: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredMaskingRuleSummaryStatus(StrEnum):
    """Where a tiered masking rule summary is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredMaskingRuleSummary:
    """A tiered masking rule summary. Its code is unique within a tenant."""

    code: str
    label: str
    active: bool
    batch_size: int
    archived: bool
    category: str
    name: str
    model_id: str
    checksum: str
    row_count: int
    status: TieredMaskingRuleSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredMaskingRuleSummaryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredMaskingRuleSummaryStatus) -> bool:
        match self.status:
            case TieredMaskingRuleSummaryStatus.DRAFT:
                match next_:
                    case TieredMaskingRuleSummaryStatus.SUSPENDED | TieredMaskingRuleSummaryStatus.CLOSED:
                        return True
                return False
            case TieredMaskingRuleSummaryStatus.PENDING:
                return next_ == TieredMaskingRuleSummaryStatus.ACTIVE or next_ == TieredMaskingRuleSummaryStatus.SUSPENDED
            case TieredMaskingRuleSummaryStatus.ACTIVE:
                return next_ == TieredMaskingRuleSummaryStatus.SUSPENDED or next_ == TieredMaskingRuleSummaryStatus.CLOSED
            case TieredMaskingRuleSummaryStatus.SUSPENDED:
                return next_ == TieredMaskingRuleSummaryStatus.CLOSED
        return False

    def move_to(self, next_: TieredMaskingRuleSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered masking rule summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_exposure(self) -> float:
        return round(float(self.row_count) + float(self.batch_size), 2)

    def copy(self) -> TieredMaskingRuleSummary:
        return TieredMaskingRuleSummary(
            code=self.code,
            label=self.label,
            active=self.active,
            batch_size=self.batch_size,
            archived=self.archived,
            category=self.category,
            name=self.name,
            model_id=self.model_id,
            checksum=self.checksum,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_tiered_masking_rule_summary(code: str, label: str) -> TieredMaskingRuleSummary:
    """Starts a tiered masking rule summary in status draft."""
    return TieredMaskingRuleSummary(
        code=code,
        label=label,
        active=False,
        batch_size=0,
        archived=False,
        category="",
        name="",
        model_id="",
        checksum="",
        row_count=0,
        status=TieredMaskingRuleSummaryStatus.DRAFT,
    )


class TieredMaskingRuleSummaryRule(Protocol):
    """A rule a tiered masking rule summary must pass. Check returns its problems, or none."""

    def check(self, item: TieredMaskingRuleSummary) -> list[str]: ...


@dataclass
class TieredMaskingRuleSummaryLabelLengthRule:
    max_length: int

    def check(self, item: TieredMaskingRuleSummary) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredMaskingRuleSummaryCodePrefixRule:
    prefix: str

    def check(self, item: TieredMaskingRuleSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredMaskingRuleSummaryBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: TieredMaskingRuleSummary) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredMaskingRuleSummaryValidator:
    """Runs every rule of a tiered masking rule summary."""

    rules: list[TieredMaskingRuleSummaryRule]

    def validate(self, item: TieredMaskingRuleSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredMaskingRuleSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredMaskingRuleSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_masking_rule_summary_validator() -> TieredMaskingRuleSummaryValidator:
    return TieredMaskingRuleSummaryValidator(
        rules=[TieredMaskingRuleSummaryLabelLengthRule(max_length=16), TieredMaskingRuleSummaryCodePrefixRule(prefix="X"), TieredMaskingRuleSummaryBatchSizeRangeRule(min=16, max=64)],
    )


class TieredMaskingRuleSummaryStore(Protocol):
    """Keeps tiered masking rule summaries by code."""

    def find(self, code: str) -> TieredMaskingRuleSummary | None: ...

    def save(self, item: TieredMaskingRuleSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredMaskingRuleSummary]: ...


@dataclass
class MemoryTieredMaskingRuleSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredMaskingRuleSummary]
    order: list[str]

    def find(self, code: str) -> TieredMaskingRuleSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredMaskingRuleSummary) -> None:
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

    def list(self) -> list[TieredMaskingRuleSummary]:
        out: list[TieredMaskingRuleSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_masking_rule_summary_store() -> TieredMaskingRuleSummaryStore:
    return MemoryTieredMaskingRuleSummaryStore(items={}, order=[])


@dataclass
class CachedTieredMaskingRuleSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredMaskingRuleSummaryStore
    entries: dict[str, TieredMaskingRuleSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredMaskingRuleSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredMaskingRuleSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredMaskingRuleSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredMaskingRuleSummary]:
        return self.inner.list()


def new_cached_tiered_masking_rule_summary_store(
    inner: MemoryTieredMaskingRuleSummaryStore,
    ttl: int,
    clock: Clock,
) -> TieredMaskingRuleSummaryStore:
    return CachedTieredMaskingRuleSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredMaskingRuleSummaryQuery:
    """Selects tiered masking rule summaries. Empty fields match all."""

    category: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredMaskingRuleSummary) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredMaskingRuleSummary]) -> list[TieredMaskingRuleSummary]:
        matched: list[TieredMaskingRuleSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_masking_rule_summaries(
    store: TieredMaskingRuleSummaryStore,
    query: TieredMaskingRuleSummaryQuery,
) -> list[TieredMaskingRuleSummary]:
    return query.apply(store.list())


class TieredMaskingRuleSummaryFactor(Protocol):
    """One step of the tiered masking rule summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredMaskingRuleSummary, value: float) -> float: ...


@dataclass
class RoundingTieredMaskingRuleSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredMaskingRuleSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumTieredMaskingRuleSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredMaskingRuleSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentTieredMaskingRuleSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredMaskingRuleSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedTieredMaskingRuleSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredMaskingRuleSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredMaskingRuleSummaryBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: TieredMaskingRuleSummary, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class TieredTieredMaskingRuleSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredMaskingRuleSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredMaskingRuleSummaryEngine:
    """Runs the tiered masking rule summary steps in order and keeps a trace of each."""

    steps: list[TieredMaskingRuleSummaryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredMaskingRuleSummary) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredMaskingRuleSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_masking_rule_summary_engine(flags: Registry) -> TieredMaskingRuleSummaryEngine:
    return TieredMaskingRuleSummaryEngine(
        steps=[RoundingTieredMaskingRuleSummaryAdjuster(step=0.05), MinimumTieredMaskingRuleSummaryAdjuster(minimum=4.9), PercentTieredMaskingRuleSummaryAdjuster(percent=-18.6), FlaggedTieredMaskingRuleSummaryAdjuster(flags=flags, flag="tiered-masking-rule-summary-regional", percent=-0.9), TieredMaskingRuleSummaryBatchSizeOffsetAdjuster(weight=1.21), TieredTieredMaskingRuleSummaryAdjuster(bounds=[3805.0, 7292.0, 7434.0, 8386.0], rates=[1.02, 1.08, 1.15, 1.15])],
        trace=[],
        floor=2.3,
        ceiling=77398.7,
    )


@dataclass
class TieredMaskingRuleSummaryReport:
    """Totals of tiered masking rule summaries by category."""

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


def build_tiered_masking_rule_summary_report(
    title: str,
    items: list[TieredMaskingRuleSummary],
    clock: Clock,
) -> TieredMaskingRuleSummaryReport:
    groups: dict[str, list[TieredMaskingRuleSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredMaskingRuleSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return TieredMaskingRuleSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_masking_rule_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_tiered_masking_rule_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_masking_rule_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5895.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5895.0:
            break
        spent += amount
        accepted += 1
    return accepted
