"""Budget summaries: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.entry.adaptive_storage_tier_entry import (
    normalize_adaptive_storage_tier_entry_code,
)
from acme_data.domains.costops.storage_tier.entry.fallback_storage_tier_ledger import FallbackStorageTierLedger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BudgetSummaryStatus(StrEnum):
    """Where a budget summary is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BudgetSummary:
    """One budget summary, with what the planners need to act on it."""

    code: str
    title: str
    external_ref: str
    model_id: str
    null_ratio: float
    phone: str
    schema_version: int
    locale: str
    segment: str
    status: BudgetSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetSummaryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BudgetSummaryStatus) -> bool:
        match self.status:
            case BudgetSummaryStatus.OPEN:
                return next_ == BudgetSummaryStatus.IN_REVIEW or next_ == BudgetSummaryStatus.ARCHIVED
            case BudgetSummaryStatus.IN_REVIEW:
                match next_:
                    case BudgetSummaryStatus.RESOLVED | BudgetSummaryStatus.REOPENED:
                        return True
                return False
            case BudgetSummaryStatus.RESOLVED:
                return next_ == BudgetSummaryStatus.REOPENED
            case BudgetSummaryStatus.REOPENED:
                match next_:
                    case BudgetSummaryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'budget summary'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.schema_version) * self.null_ratio, 2)

    def copy(self) -> BudgetSummary:
        return BudgetSummary(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            model_id=self.model_id,
            null_ratio=self.null_ratio,
            phone=self.phone,
            schema_version=self.schema_version,
            locale=self.locale,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_budget_summary(code: str, title: str) -> BudgetSummary:
    """Starts a budget summary in status open."""
    return BudgetSummary(
        code=code,
        title=title,
        external_ref="",
        model_id="",
        null_ratio=0.0,
        phone="",
        schema_version=0,
        locale="",
        segment="",
        status=BudgetSummaryStatus.OPEN,
    )


class BudgetSummaryRule(Protocol):
    """A rule a budget summary must pass. Check returns its problems, or none."""

    def check(self, item: BudgetSummary) -> list[str]: ...


@dataclass
class BudgetSummaryRequiredModelIdRule:
    message: str

    def check(self, item: BudgetSummary) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetSummaryRequiredCodeRule:
    message: str

    def check(self, item: BudgetSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetSummarySchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: BudgetSummary) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class BudgetSummaryNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: BudgetSummary) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BudgetSummaryExternalRefLengthRule:
    max_length: int

    def check(self, item: BudgetSummary) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetSummaryModelIdLengthRule:
    max_length: int

    def check(self, item: BudgetSummary) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetSummaryValidator:
    """Runs every rule of a budget summary."""

    rules: list[BudgetSummaryRule]

    def validate(self, item: BudgetSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BudgetSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_summary_validator() -> BudgetSummaryValidator:
    return BudgetSummaryValidator(
        rules=[BudgetSummaryRequiredModelIdRule(message="budget summary needs a value"), BudgetSummaryRequiredCodeRule(message="budget summary needs a value"), BudgetSummarySchemaVersionRangeRule(min=64, max=3600), BudgetSummaryNullRatioRangeRule(min=8.7, max=3827.8), BudgetSummaryExternalRefLengthRule(max_length=1000), BudgetSummaryModelIdLengthRule(max_length=64)],
    )


class BudgetSummaryStore(Protocol):
    """Keeps budget summaries by code."""

    def find(self, code: str) -> BudgetSummary | None: ...

    def save(self, item: BudgetSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetSummary]: ...


@dataclass
class MemoryBudgetSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetSummary]
    order: list[str]

    def find(self, code: str) -> BudgetSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetSummary) -> None:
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

    def list(self) -> list[BudgetSummary]:
        out: list[BudgetSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_summary_store() -> BudgetSummaryStore:
    return MemoryBudgetSummaryStore(items={}, order=[])


@dataclass
class CachedBudgetSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetSummaryStore
    entries: dict[str, BudgetSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetSummary]:
        return self.inner.list()


def new_cached_budget_summary_store(inner: MemoryBudgetSummaryStore, ttl: int, clock: Clock) -> BudgetSummaryStore:
    return CachedBudgetSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetSummaryQuery:
    """Selects budget summaries. Empty fields match all."""

    locale: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetSummary) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetSummary]) -> list[BudgetSummary]:
        matched: list[BudgetSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_summaries(store: BudgetSummaryStore, query: BudgetSummaryQuery) -> list[BudgetSummary]:
    return query.apply(store.list())


class BudgetSummaryStep(Protocol):
    """One step of the budget summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetSummary, value: float) -> float: ...


@dataclass
class CapBudgetSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BudgetSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentBudgetSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BudgetSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBudgetSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BudgetSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LocaleBudgetSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: BudgetSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BudgetSummarySchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: BudgetSummary, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class FlaggedBudgetSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BudgetSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BudgetSummaryEngine:
    """Runs the budget summary steps in order and keeps a trace of each."""

    steps: list[BudgetSummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BudgetSummary) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[BudgetSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_budget_summary_engine(flags: Registry) -> BudgetSummaryEngine:
    return BudgetSummaryEngine(
        steps=[CapBudgetSummaryAdjuster(cap=41887.0), PercentBudgetSummaryAdjuster(percent=1.8), TieredBudgetSummaryAdjuster(bounds=[5860.0, 7348.0], rates=[1.02, 0.91]), LocaleBudgetSummaryAdjuster(factors={"west": 0.99, "south": 1.23, "online": 0.76}), BudgetSummarySchemaVersionOffsetAdjuster(weight=0.24), FlaggedBudgetSummaryAdjuster(flags=flags, flag="budget-summary-primary", percent=1.0)],
        trace=[],
        floor=1.0,
        ceiling=31051.7,
    )


@dataclass
class BudgetSummaryView:
    """How screens and exports show a budget summary."""

    code_text: str
    title: str
    external_ref_text: str
    model_id: str
    null_ratio_text: str
    phone: str
    schema_version: str
    locale: str
    segment: str
    status_label: str


def to_budget_summary_view(item: BudgetSummary) -> BudgetSummaryView:
    return BudgetSummaryView(
        code_text=item.code,
        title=truncate(item.title, 120),
        external_ref_text=truncate(item.external_ref, 80),
        model_id=item.model_id,
        null_ratio_text=format(item.null_ratio, ".2f"),
        phone=item.phone,
        schema_version=str(item.schema_version),
        locale=truncate(item.locale, 120),
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_budget_summary_views(items: list[BudgetSummary]) -> list[BudgetSummaryView]:
    views: list[BudgetSummaryView] = []
    for item in items:
        views.append(to_budget_summary_view(item))
    return views


def sum_budget_summary_view(view: BudgetSummaryView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_schema_version = int(view.schema_version)
    return parsed_null_ratio + float(parsed_schema_version)


@dataclass
class BudgetSummaryReport:
    """Totals of budget summaries by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_budget_summary_report(title: str, items: list[BudgetSummary], clock: Clock) -> BudgetSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return BudgetSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_budget_summary_code(code: str) -> str:
    """Puts a budget summary code in its canonical BS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BS-"):
        return clean
    return f"BS-{clean.replace(' ', '-')}"


def budget_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11906.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11906.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_fallback_storage_tier_ledgers_for_summary(items: list[FallbackStorageTierLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_budget_summaries_from_ledger(items: list[FallbackStorageTierLedger]) -> list[BudgetSummary]:
    out: list[BudgetSummary] = []
    for item in items:
        derived = new_budget_summary(item.code + "-plan", item.label())
        out.append(derived)
    return out


def merge_budget_summary(item: BudgetSummary) -> str:
    return normalize_adaptive_storage_tier_entry_code(item.code)
