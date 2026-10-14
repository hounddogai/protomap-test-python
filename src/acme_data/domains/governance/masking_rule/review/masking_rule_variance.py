"""Masking rule variances: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MaskingRuleVarianceStatus(StrEnum):
    """Where a masking rule variance is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class MaskingRuleVariance:
    """A masking rule variance as the masking rule team keeps it."""

    code: str
    title: str
    minimum: float
    ratio: float
    window_days: int
    schema_version: int
    label: str
    watermark: int
    amount: float
    status: MaskingRuleVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleVarianceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleVarianceStatus) -> bool:
        match self.status:
            case MaskingRuleVarianceStatus.NEW:
                return next_ == MaskingRuleVarianceStatus.RUNNING
            case MaskingRuleVarianceStatus.QUEUED:
                match next_:
                    case MaskingRuleVarianceStatus.RUNNING | MaskingRuleVarianceStatus.FAILED:
                        return True
                return False
            case MaskingRuleVarianceStatus.RUNNING:
                return next_ == MaskingRuleVarianceStatus.DONE or next_ == MaskingRuleVarianceStatus.FAILED
            case MaskingRuleVarianceStatus.DONE:
                match next_:
                    case MaskingRuleVarianceStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: MaskingRuleVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'masking rule variance'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.schema_version) * float(self.watermark), 2)

    def copy(self) -> MaskingRuleVariance:
        return MaskingRuleVariance(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            ratio=self.ratio,
            window_days=self.window_days,
            schema_version=self.schema_version,
            label=self.label,
            watermark=self.watermark,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_masking_rule_variance(code: str, title: str) -> MaskingRuleVariance:
    """Starts a masking rule variance in status new."""
    return MaskingRuleVariance(
        code=code,
        title=title,
        minimum=0.0,
        ratio=0.0,
        window_days=0,
        schema_version=0,
        label="",
        watermark=0,
        amount=0.0,
        status=MaskingRuleVarianceStatus.NEW,
    )


class MaskingRuleVarianceStore(Protocol):
    """Keeps masking rule variances by code."""

    def find(self, code: str) -> MaskingRuleVariance | None: ...

    def save(self, item: MaskingRuleVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleVariance]: ...


@dataclass
class MemoryMaskingRuleVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleVariance]
    order: list[str]

    def find(self, code: str) -> MaskingRuleVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleVariance) -> None:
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

    def list(self) -> list[MaskingRuleVariance]:
        out: list[MaskingRuleVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_variance_store() -> MaskingRuleVarianceStore:
    return MemoryMaskingRuleVarianceStore(items={}, order=[])


@dataclass
class CachedMaskingRuleVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleVarianceStore
    entries: dict[str, MaskingRuleVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleVariance]:
        return self.inner.list()


def new_cached_masking_rule_variance_store(
    inner: MemoryMaskingRuleVarianceStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleVarianceStore:
    return CachedMaskingRuleVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class MaskingRuleVarianceQuery:
    """Selects masking rule variances. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleVariance) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleVariance]) -> list[MaskingRuleVariance]:
        matched: list[MaskingRuleVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_variances(
    store: MaskingRuleVarianceStore,
    query: MaskingRuleVarianceQuery,
) -> list[MaskingRuleVariance]:
    return query.apply(store.list())


@dataclass
class MaskingRuleVarianceView:
    """How screens and exports show a masking rule variance."""

    code: str
    title: str
    minimum: str
    ratio: str
    window_days: str
    schema_version: str
    label_text: str
    watermark: str
    amount_text: str
    status_label: str


def to_masking_rule_variance_view(item: MaskingRuleVariance) -> MaskingRuleVarianceView:
    return MaskingRuleVarianceView(
        code=item.code,
        title=item.title,
        minimum=format(item.minimum, ".2f"),
        ratio=format(item.ratio, ".2f"),
        window_days=str(item.window_days),
        schema_version=str(item.schema_version),
        label_text=truncate(item.label, 64),
        watermark=str(item.watermark),
        amount_text=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_masking_rule_variance_views(items: list[MaskingRuleVariance]) -> list[MaskingRuleVarianceView]:
    views: list[MaskingRuleVarianceView] = []
    for item in items:
        views.append(to_masking_rule_variance_view(item))
    return views


def sum_masking_rule_variance_view(view: MaskingRuleVarianceView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_ratio = float(view.ratio)
    parsed_window_days = int(view.window_days)
    return parsed_minimum + parsed_ratio + float(parsed_window_days)


@dataclass
class MaskingRuleVarianceReport:
    """Totals of masking rule variances by title."""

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


def build_masking_rule_variance_report(
    title: str,
    items: list[MaskingRuleVariance],
    clock: Clock,
) -> MaskingRuleVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return MaskingRuleVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_masking_rule_variance(score: float) -> str:
    """Names the band a masking rule variance score falls in."""
    if score < 52.1:
        return "elevated"
    if score < 52.4:
        return "critical"
    if score < 72.6:
        return "minimal"
    return "low"


def masking_rule_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.25
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_masking_rule_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("masking-rule-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
