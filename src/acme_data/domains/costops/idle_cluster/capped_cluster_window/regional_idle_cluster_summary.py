"""Regional idle cluster summaries: the record, its validation rules, stores, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.schedule.batched_query_cost_schedule import (
    batched_query_cost_schedule_bucket,
)
from acme_data.domains.costops.query_cost.schedule.pending_query_cost_score import PendingQueryCostScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalIdleClusterSummaryStatus(StrEnum):
    """Where a regional idle cluster summary is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalIdleClusterSummary:
    """A regional idle cluster summary. Its code is unique within a tenant."""

    code: str
    title: str
    priority: int
    summary: str
    limit: int
    pinned: bool
    status: RegionalIdleClusterSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalIdleClusterSummaryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalIdleClusterSummaryStatus) -> bool:
        match self.status:
            case RegionalIdleClusterSummaryStatus.PROPOSED:
                match next_:
                    case RegionalIdleClusterSummaryStatus.APPROVED:
                        return True
                return False
            case RegionalIdleClusterSummaryStatus.APPROVED:
                return next_ == RegionalIdleClusterSummaryStatus.WITHDRAWN
            case RegionalIdleClusterSummaryStatus.REJECTED:
                match next_:
                    case RegionalIdleClusterSummaryStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalIdleClusterSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional idle cluster summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_value(self) -> float:
        return round(float(self.priority) - float(self.limit), 2)

    def copy(self) -> RegionalIdleClusterSummary:
        return RegionalIdleClusterSummary(
            code=self.code,
            title=self.title,
            priority=self.priority,
            summary=self.summary,
            limit=self.limit,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_idle_cluster_summary(code: str, title: str) -> RegionalIdleClusterSummary:
    """Starts a regional idle cluster summary in status proposed."""
    return RegionalIdleClusterSummary(
        code=code,
        title=title,
        priority=0,
        summary="",
        limit=0,
        pinned=False,
        status=RegionalIdleClusterSummaryStatus.PROPOSED,
    )


class RegionalIdleClusterSummaryRule(Protocol):
    """A rule a regional idle cluster summary must pass. Check returns its problems, or none."""

    def check(self, item: RegionalIdleClusterSummary) -> list[str]: ...


@dataclass
class RegionalIdleClusterSummaryCodePrefixRule:
    prefix: str

    def check(self, item: RegionalIdleClusterSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalIdleClusterSummaryRequiredTitleRule:
    message: str

    def check(self, item: RegionalIdleClusterSummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalIdleClusterSummarySummaryLengthRule:
    max_length: int

    def check(self, item: RegionalIdleClusterSummary) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalIdleClusterSummaryValidator:
    """Runs every rule of a regional idle cluster summary."""

    rules: list[RegionalIdleClusterSummaryRule]

    def validate(self, item: RegionalIdleClusterSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalIdleClusterSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalIdleClusterSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_idle_cluster_summary_validator() -> RegionalIdleClusterSummaryValidator:
    return RegionalIdleClusterSummaryValidator(
        rules=[RegionalIdleClusterSummaryCodePrefixRule(prefix="ACM"), RegionalIdleClusterSummaryRequiredTitleRule(message="regional idle cluster summary needs an entry"), RegionalIdleClusterSummarySummaryLengthRule(max_length=32)],
    )


class RegionalIdleClusterSummaryStore(Protocol):
    """Keeps regional idle cluster summaries by code."""

    def find(self, code: str) -> RegionalIdleClusterSummary | None: ...

    def save(self, item: RegionalIdleClusterSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalIdleClusterSummary]: ...


@dataclass
class MemoryRegionalIdleClusterSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalIdleClusterSummary]
    order: list[str]

    def find(self, code: str) -> RegionalIdleClusterSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalIdleClusterSummary) -> None:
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

    def list(self) -> list[RegionalIdleClusterSummary]:
        out: list[RegionalIdleClusterSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_idle_cluster_summary_store() -> RegionalIdleClusterSummaryStore:
    return MemoryRegionalIdleClusterSummaryStore(items={}, order=[])


@dataclass
class CachedRegionalIdleClusterSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalIdleClusterSummaryStore
    entries: dict[str, RegionalIdleClusterSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalIdleClusterSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalIdleClusterSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalIdleClusterSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalIdleClusterSummary]:
        return self.inner.list()


def new_cached_regional_idle_cluster_summary_store(
    inner: MemoryRegionalIdleClusterSummaryStore,
    ttl: int,
    clock: Clock,
) -> RegionalIdleClusterSummaryStore:
    return CachedRegionalIdleClusterSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalIdleClusterSummaryQuery:
    """Selects regional idle cluster summaries. Empty fields match all."""

    title: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalIdleClusterSummary) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalIdleClusterSummary]) -> list[RegionalIdleClusterSummary]:
        matched: list[RegionalIdleClusterSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_idle_cluster_summaries(
    store: RegionalIdleClusterSummaryStore,
    query: RegionalIdleClusterSummaryQuery,
) -> list[RegionalIdleClusterSummary]:
    return query.apply(store.list())


@dataclass
class RegionalIdleClusterSummaryView:
    """How screens and exports show a regional idle cluster summary."""

    code_text: str
    title: str
    priority: str
    summary: str
    limit_text: str
    pinned: str
    status_label: str


def to_regional_idle_cluster_summary_view(item: RegionalIdleClusterSummary) -> RegionalIdleClusterSummaryView:
    return RegionalIdleClusterSummaryView(
        code_text=item.code,
        title=item.title,
        priority=str(item.priority),
        summary=truncate(item.summary, 80),
        limit_text=str(item.limit),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_regional_idle_cluster_summary_views(
    items: list[RegionalIdleClusterSummary],
) -> list[RegionalIdleClusterSummaryView]:
    views: list[RegionalIdleClusterSummaryView] = []
    for item in items:
        views.append(to_regional_idle_cluster_summary_view(item))
    return views


def sum_regional_idle_cluster_summary_view(view: RegionalIdleClusterSummaryView) -> float:
    parsed_priority = int(view.priority)
    parsed_limit = int(view.limit_text)
    return float(parsed_priority) + float(parsed_limit)


@dataclass
class RegionalIdleClusterSummaryReport:
    """Totals of regional idle cluster summaries by title."""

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


def build_regional_idle_cluster_summary_report(
    title: str,
    items: list[RegionalIdleClusterSummary],
    clock: Clock,
) -> RegionalIdleClusterSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return RegionalIdleClusterSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_regional_idle_cluster_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_regional_idle_cluster_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-idle-cluster-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_idle_cluster_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.14
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_regional_idle_cluster_summary_code(code: str) -> str:
    """Puts a regional idle cluster summary code in its canonical RICS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RICS-"):
        return clean
    return f"RICS-{clean.replace(' ', '-')}"


def summarize_pending_query_cost_scores_for_summary(items: list[PendingQueryCostScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_regional_idle_cluster_summaries_from_score(
    items: list[PendingQueryCostScore],
) -> list[RegionalIdleClusterSummary]:
    out: list[RegionalIdleClusterSummary] = []
    for item in items:
        derived = new_regional_idle_cluster_summary(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def match_regional_idle_cluster_summary(item: RegionalIdleClusterSummary) -> str:
    return batched_query_cost_schedule_bucket(item.adjusted_value())
