"""Global variant ledgers: the record, its validation rules, stores, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.metric_exception.regional_metric_summary import (
    RegionalMetricSummary,
    normalize_regional_metric_summary_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalVariantLedgerStatus(StrEnum):
    """Where a global variant ledger is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalVariantLedger:
    """A global variant ledger as the variant team keeps it."""

    code: str
    name: str
    version: int
    channel: str
    active: bool
    null_ratio: float
    status: GlobalVariantLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalVariantLedgerStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalVariantLedgerStatus) -> bool:
        match self.status:
            case GlobalVariantLedgerStatus.PROPOSED:
                return next_ == GlobalVariantLedgerStatus.REJECTED
            case GlobalVariantLedgerStatus.APPROVED:
                return next_ == GlobalVariantLedgerStatus.REJECTED
            case GlobalVariantLedgerStatus.REJECTED:
                return next_ == GlobalVariantLedgerStatus.WITHDRAWN
        return False

    def move_to(self, next_: GlobalVariantLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global variant ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_total(self) -> float:
        return round(float(self.version) * self.null_ratio, 2)

    def copy(self) -> GlobalVariantLedger:
        return GlobalVariantLedger(
            code=self.code,
            name=self.name,
            version=self.version,
            channel=self.channel,
            active=self.active,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_global_variant_ledger(code: str, name: str) -> GlobalVariantLedger:
    """Starts a global variant ledger in status proposed."""
    return GlobalVariantLedger(
        code=code,
        name=name,
        version=0,
        channel="",
        active=False,
        null_ratio=0.0,
        status=GlobalVariantLedgerStatus.PROPOSED,
    )


class GlobalVariantLedgerRule(Protocol):
    """A rule a global variant ledger must pass. Check returns its problems, or none."""

    def check(self, item: GlobalVariantLedger) -> list[str]: ...


@dataclass
class GlobalVariantLedgerCodeLengthRule:
    max_length: int

    def check(self, item: GlobalVariantLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalVariantLedgerActiveGuardRule:
    limit: int

    def check(self, item: GlobalVariantLedger) -> list[str]:
        if item.active and item.version > self.limit:
            return [f"version {item.version} exceeds {self.limit} while active"]
        return []


@dataclass
class GlobalVariantLedgerRequiredChannelRule:
    message: str

    def check(self, item: GlobalVariantLedger) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalVariantLedgerRequiredCodeRule:
    message: str

    def check(self, item: GlobalVariantLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalVariantLedgerChannelLengthRule:
    max_length: int

    def check(self, item: GlobalVariantLedger) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalVariantLedgerValidator:
    """Runs every rule of a global variant ledger."""

    rules: list[GlobalVariantLedgerRule]

    def validate(self, item: GlobalVariantLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalVariantLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalVariantLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_variant_ledger_validator() -> GlobalVariantLedgerValidator:
    return GlobalVariantLedgerValidator(
        rules=[GlobalVariantLedgerCodeLengthRule(max_length=64), GlobalVariantLedgerActiveGuardRule(limit=120), GlobalVariantLedgerRequiredChannelRule(message="global variant ledger needs a value"), GlobalVariantLedgerRequiredCodeRule(message="global variant ledger needs this field"), GlobalVariantLedgerChannelLengthRule(max_length=16)],
    )


class GlobalVariantLedgerStore(Protocol):
    """Keeps global variant ledgers by code."""

    def find(self, code: str) -> GlobalVariantLedger | None: ...

    def save(self, item: GlobalVariantLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalVariantLedger]: ...


@dataclass
class MemoryGlobalVariantLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalVariantLedger]
    order: list[str]

    def find(self, code: str) -> GlobalVariantLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalVariantLedger) -> None:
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

    def list(self) -> list[GlobalVariantLedger]:
        out: list[GlobalVariantLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_variant_ledger_store() -> GlobalVariantLedgerStore:
    return MemoryGlobalVariantLedgerStore(items={}, order=[])


@dataclass
class CachedGlobalVariantLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalVariantLedgerStore
    entries: dict[str, GlobalVariantLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalVariantLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalVariantLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalVariantLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalVariantLedger]:
        return self.inner.list()


def new_cached_global_variant_ledger_store(
    inner: MemoryGlobalVariantLedgerStore,
    ttl: int,
    clock: Clock,
) -> GlobalVariantLedgerStore:
    return CachedGlobalVariantLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalVariantLedgerQuery:
    """Selects global variant ledgers. Empty fields match all."""

    channel: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalVariantLedger) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalVariantLedger]) -> list[GlobalVariantLedger]:
        matched: list[GlobalVariantLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_variant_ledgers(
    store: GlobalVariantLedgerStore,
    query: GlobalVariantLedgerQuery,
) -> list[GlobalVariantLedger]:
    return query.apply(store.list())


@dataclass
class GlobalVariantLedgerView:
    """How screens and exports show a global variant ledger."""

    code_text: str
    name: str
    version: str
    channel_text: str
    active: str
    null_ratio_text: str
    status_label: str


def to_global_variant_ledger_view(item: GlobalVariantLedger) -> GlobalVariantLedgerView:
    return GlobalVariantLedgerView(
        code_text=truncate(item.code, 120),
        name=truncate(item.name, 120),
        version=str(item.version),
        channel_text=item.channel,
        active=f"{item.active}",
        null_ratio_text=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_variant_ledger_views(items: list[GlobalVariantLedger]) -> list[GlobalVariantLedgerView]:
    views: list[GlobalVariantLedgerView] = []
    for item in items:
        views.append(to_global_variant_ledger_view(item))
    return views


def sum_global_variant_ledger_view(view: GlobalVariantLedgerView) -> float:
    parsed_version = int(view.version)
    parsed_null_ratio = float(view.null_ratio_text)
    return float(parsed_version) + parsed_null_ratio


@dataclass
class GlobalVariantLedgerReport:
    """Totals of global variant ledgers by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_global_variant_ledger_report(
    title: str,
    items: list[GlobalVariantLedger],
    clock: Clock,
) -> GlobalVariantLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return GlobalVariantLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_global_variant_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_global_variant_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-variant-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_regional_metric_summaries_for_ledger(items: list[RegionalMetricSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_global_variant_ledgers_from_summary(items: list[RegionalMetricSummary]) -> list[GlobalVariantLedger]:
    out: list[GlobalVariantLedger] = []
    for item in items:
        derived = new_global_variant_ledger(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def score_global_variant_ledger(item: GlobalVariantLedger) -> str:
    return normalize_regional_metric_summary_code(item.code)
