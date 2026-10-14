"""Regional variant summaries: the record, its validation rules, stores, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.scheduled_analysis_metric.global_analysis_segment import (
    global_analysis_segment_weight,
)
from acme_data.domains.experimentation.analysis.scheduled_analysis_metric.seasonal_analysis_allocation import (
    SeasonalAnalysisAllocation,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalVariantSummaryStatus(StrEnum):
    """Where a regional variant summary is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalVariantSummary:
    """The record of a regional variant summary and its current status."""

    code: str
    label: str
    floor_value: float
    drift: float
    checksum: str
    external_ref: str
    window_days: int
    status: RegionalVariantSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalVariantSummaryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalVariantSummaryStatus) -> bool:
        match self.status:
            case RegionalVariantSummaryStatus.CREATED:
                return next_ == RegionalVariantSummaryStatus.PUBLISHED
            case RegionalVariantSummaryStatus.VALIDATED:
                return next_ == RegionalVariantSummaryStatus.PUBLISHED or next_ == RegionalVariantSummaryStatus.RETIRED
            case RegionalVariantSummaryStatus.PUBLISHED:
                match next_:
                    case RegionalVariantSummaryStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalVariantSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional variant summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional variant summary'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.window_days) - self.drift, 2)

    def copy(self) -> RegionalVariantSummary:
        return RegionalVariantSummary(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            drift=self.drift,
            checksum=self.checksum,
            external_ref=self.external_ref,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_variant_summary(code: str, label: str) -> RegionalVariantSummary:
    """Starts a regional variant summary in status created."""
    return RegionalVariantSummary(
        code=code,
        label=label,
        floor_value=0.0,
        drift=0.0,
        checksum="",
        external_ref="",
        window_days=0,
        status=RegionalVariantSummaryStatus.CREATED,
    )


class RegionalVariantSummaryRule(Protocol):
    """A rule a regional variant summary must pass. Check returns its problems, or none."""

    def check(self, item: RegionalVariantSummary) -> list[str]: ...


@dataclass
class RegionalVariantSummaryRequiredChecksumRule:
    message: str

    def check(self, item: RegionalVariantSummary) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalVariantSummaryDriftRangeRule:
    min: float
    max: float

    def check(self, item: RegionalVariantSummary) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalVariantSummaryRequiredExternalRefRule:
    message: str

    def check(self, item: RegionalVariantSummary) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalVariantSummaryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalVariantSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class RegionalVariantSummaryRequiredCodeRule:
    message: str

    def check(self, item: RegionalVariantSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalVariantSummaryExternalRefLengthRule:
    max_length: int

    def check(self, item: RegionalVariantSummary) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalVariantSummaryValidator:
    """Runs every rule of a regional variant summary."""

    rules: list[RegionalVariantSummaryRule]

    def validate(self, item: RegionalVariantSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalVariantSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalVariantSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_variant_summary_validator() -> RegionalVariantSummaryValidator:
    return RegionalVariantSummaryValidator(
        rules=[RegionalVariantSummaryRequiredChecksumRule(message="regional variant summary needs an entry"), RegionalVariantSummaryDriftRangeRule(min=2.9, max=2929.8), RegionalVariantSummaryRequiredExternalRefRule(message="regional variant summary needs this field"), RegionalVariantSummaryAllowedCodeRule(allowed=["batched", "tiered", "capped"]), RegionalVariantSummaryRequiredCodeRule(message="regional variant summary needs a value"), RegionalVariantSummaryExternalRefLengthRule(max_length=64)],
    )


class RegionalVariantSummaryStore(Protocol):
    """Keeps regional variant summaries by code."""

    def find(self, code: str) -> RegionalVariantSummary | None: ...

    def save(self, item: RegionalVariantSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalVariantSummary]: ...


@dataclass
class MemoryRegionalVariantSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalVariantSummary]
    order: list[str]

    def find(self, code: str) -> RegionalVariantSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalVariantSummary) -> None:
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

    def list(self) -> list[RegionalVariantSummary]:
        out: list[RegionalVariantSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_variant_summary_store() -> RegionalVariantSummaryStore:
    return MemoryRegionalVariantSummaryStore(items={}, order=[])


@dataclass
class CachedRegionalVariantSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalVariantSummaryStore
    entries: dict[str, RegionalVariantSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalVariantSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalVariantSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalVariantSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalVariantSummary]:
        return self.inner.list()


def new_cached_regional_variant_summary_store(
    inner: MemoryRegionalVariantSummaryStore,
    ttl: int,
    clock: Clock,
) -> RegionalVariantSummaryStore:
    return CachedRegionalVariantSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalVariantSummaryQuery:
    """Selects regional variant summaries. Empty fields match all."""

    label: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalVariantSummary) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalVariantSummary]) -> list[RegionalVariantSummary]:
        matched: list[RegionalVariantSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_variant_summaries(
    store: RegionalVariantSummaryStore,
    query: RegionalVariantSummaryQuery,
) -> list[RegionalVariantSummary]:
    return query.apply(store.list())


@dataclass
class RegionalVariantSummaryView:
    """How screens and exports show a regional variant summary."""

    code: str
    label: str
    floor_value: str
    drift: str
    checksum: str
    external_ref: str
    window_days_text: str
    status_label: str


def to_regional_variant_summary_view(item: RegionalVariantSummary) -> RegionalVariantSummaryView:
    return RegionalVariantSummaryView(
        code=truncate(item.code, 64),
        label=item.label,
        floor_value=format(item.floor_value, ".2f"),
        drift=format(item.drift, ".2f"),
        checksum=truncate(item.checksum, 40),
        external_ref=item.external_ref,
        window_days_text=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_regional_variant_summary_views(items: list[RegionalVariantSummary]) -> list[RegionalVariantSummaryView]:
    views: list[RegionalVariantSummaryView] = []
    for item in items:
        views.append(to_regional_variant_summary_view(item))
    return views


def sum_regional_variant_summary_view(view: RegionalVariantSummaryView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_drift = float(view.drift)
    parsed_window_days = int(view.window_days_text)
    return parsed_floor_value + parsed_drift + float(parsed_window_days)


@dataclass
class RegionalVariantSummaryReport:
    """Totals of regional variant summaries by label."""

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


def build_regional_variant_summary_report(
    title: str,
    items: list[RegionalVariantSummary],
    clock: Clock,
) -> RegionalVariantSummaryReport:
    groups: dict[str, list[RegionalVariantSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalVariantSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return RegionalVariantSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalVariantSummaryWorkflow:
    """Moves regional variant summaries through their life cycle and keeps a journal of what it did."""

    store: RegionalVariantSummaryStore
    validator: RegionalVariantSummaryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional variant summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalVariantSummaryStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional variant summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalVariantSummaryStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_regional_variant_summary_workflow(
    store: RegionalVariantSummaryStore,
    clock: Clock,
) -> RegionalVariantSummaryWorkflow:
    return RegionalVariantSummaryWorkflow(
        store=store,
        validator=default_regional_variant_summary_validator(),
        clock=clock,
        journal=[],
    )


def regional_variant_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57537.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57537.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_regional_variant_summary(score: float) -> str:
    """Names the band a regional variant summary score falls in."""
    if score < 11.2:
        return "minimal"
    if score < 92.5:
        return "high"
    if score < 95.9:
        return "elevated"
    return "low"


def regional_variant_summary_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_seasonal_analysis_allocations_for_summary(
    items: list[SeasonalAnalysisAllocation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_regional_variant_summaries_from_allocation(
    items: list[SeasonalAnalysisAllocation],
) -> list[RegionalVariantSummary]:
    out: list[RegionalVariantSummary] = []
    for item in items:
        derived = new_regional_variant_summary(item.code + "-copy", item.label())
        out.append(derived)
    return out


def derive_regional_variant_summary(item: RegionalVariantSummary) -> float:
    return global_analysis_segment_weight(7, True)
