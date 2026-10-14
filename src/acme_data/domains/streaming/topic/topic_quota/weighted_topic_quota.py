"""Weighted topic quotas: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.default_schema_budget.schema_allocation import (
    SchemaAllocation,
    classify_schema_allocation,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedTopicQuotaStatus(StrEnum):
    """Where a weighted topic quota is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedTopicQuota:
    """A weighted topic quota as the topic team keeps it."""

    code: str
    title: str
    contact_email: str
    locale: str
    expires_at: int
    window_days: int
    model_id: str
    archived: bool
    reviewer: str
    attributes: dict[str, str]
    status: WeightedTopicQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedTopicQuotaStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedTopicQuotaStatus) -> bool:
        match self.status:
            case WeightedTopicQuotaStatus.REQUESTED:
                return next_ == WeightedTopicQuotaStatus.GRANTED or next_ == WeightedTopicQuotaStatus.EXPIRED
            case WeightedTopicQuotaStatus.GRANTED:
                return next_ == WeightedTopicQuotaStatus.EXPIRED
            case WeightedTopicQuotaStatus.REVOKED:
                match next_:
                    case WeightedTopicQuotaStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedTopicQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted topic quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_load(self) -> float:
        return round(float(self.expires_at) - float(self.window_days), 2)

    def copy(self) -> WeightedTopicQuota:
        return WeightedTopicQuota(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            locale=self.locale,
            expires_at=self.expires_at,
            window_days=self.window_days,
            model_id=self.model_id,
            archived=self.archived,
            reviewer=self.reviewer,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_weighted_topic_quota(code: str, title: str) -> WeightedTopicQuota:
    """Starts a weighted topic quota in status requested."""
    return WeightedTopicQuota(
        code=code,
        title=title,
        contact_email="",
        locale="",
        expires_at=0,
        window_days=0,
        model_id="",
        archived=False,
        reviewer="",
        attributes={},
        status=WeightedTopicQuotaStatus.REQUESTED,
    )


class WeightedTopicQuotaRule(Protocol):
    """A rule a weighted topic quota must pass. Check returns its problems, or none."""

    def check(self, item: WeightedTopicQuota) -> list[str]: ...


@dataclass
class WeightedTopicQuotaLocaleLengthRule:
    max_length: int

    def check(self, item: WeightedTopicQuota) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedTopicQuotaRequiredCodeRule:
    message: str

    def check(self, item: WeightedTopicQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedTopicQuotaRequiredLocaleRule:
    message: str

    def check(self, item: WeightedTopicQuota) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedTopicQuotaCodeLengthRule:
    max_length: int

    def check(self, item: WeightedTopicQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedTopicQuotaValidator:
    """Runs every rule of a weighted topic quota."""

    rules: list[WeightedTopicQuotaRule]

    def validate(self, item: WeightedTopicQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedTopicQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedTopicQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_topic_quota_validator() -> WeightedTopicQuotaValidator:
    return WeightedTopicQuotaValidator(
        rules=[WeightedTopicQuotaLocaleLengthRule(max_length=86400), WeightedTopicQuotaRequiredCodeRule(message="weighted topic quota needs an entry"), WeightedTopicQuotaRequiredLocaleRule(message="weighted topic quota needs an entry"), WeightedTopicQuotaCodeLengthRule(max_length=32)],
    )


class WeightedTopicQuotaStore(Protocol):
    """Keeps weighted topic quotas by code."""

    def find(self, code: str) -> WeightedTopicQuota | None: ...

    def save(self, item: WeightedTopicQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedTopicQuota]: ...


@dataclass
class MemoryWeightedTopicQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedTopicQuota]
    order: list[str]

    def find(self, code: str) -> WeightedTopicQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedTopicQuota) -> None:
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

    def list(self) -> list[WeightedTopicQuota]:
        out: list[WeightedTopicQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_topic_quota_store() -> WeightedTopicQuotaStore:
    return MemoryWeightedTopicQuotaStore(items={}, order=[])


@dataclass
class CachedWeightedTopicQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedTopicQuotaStore
    entries: dict[str, WeightedTopicQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedTopicQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedTopicQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedTopicQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedTopicQuota]:
        return self.inner.list()


def new_cached_weighted_topic_quota_store(
    inner: MemoryWeightedTopicQuotaStore,
    ttl: int,
    clock: Clock,
) -> WeightedTopicQuotaStore:
    return CachedWeightedTopicQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedTopicQuotaQuery:
    """Selects weighted topic quotas. Empty fields match all."""

    locale: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedTopicQuota) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedTopicQuota]) -> list[WeightedTopicQuota]:
        matched: list[WeightedTopicQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_topic_quotas(
    store: WeightedTopicQuotaStore,
    query: WeightedTopicQuotaQuery,
) -> list[WeightedTopicQuota]:
    return query.apply(store.list())


class WeightedTopicQuotaFactor(Protocol):
    """One step of the weighted topic quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedTopicQuota, value: float) -> float: ...


@dataclass
class LocaleWeightedTopicQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: WeightedTopicQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapWeightedTopicQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedTopicQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentWeightedTopicQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedTopicQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedTopicQuotaWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: WeightedTopicQuota, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class RoundingWeightedTopicQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedTopicQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedTopicQuotaEngine:
    """Runs the weighted topic quota steps in order and keeps a trace of each."""

    steps: list[WeightedTopicQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedTopicQuota) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[WeightedTopicQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_topic_quota_engine() -> WeightedTopicQuotaEngine:
    return WeightedTopicQuotaEngine(
        steps=[LocaleWeightedTopicQuotaAdjuster(factors={"east": 0.8}), CapWeightedTopicQuotaAdjuster(cap=3795.0), PercentWeightedTopicQuotaAdjuster(percent=-16.3), WeightedTopicQuotaWindowDaysOffsetAdjuster(weight=0.91), RoundingWeightedTopicQuotaAdjuster(step=0.5)],
        trace=[],
        floor=1.8,
        ceiling=91349.6,
    )


@dataclass
class WeightedTopicQuotaView:
    """How screens and exports show a weighted topic quota."""

    code_text: str
    title: str
    contact_email: str
    locale: str
    expires_at: str
    window_days: str
    model_id_text: str
    archived: str
    reviewer_text: str
    status_label: str


def to_weighted_topic_quota_view(item: WeightedTopicQuota) -> WeightedTopicQuotaView:
    return WeightedTopicQuotaView(
        code_text=item.code,
        title=item.title,
        contact_email=truncate(item.contact_email, 40),
        locale=item.locale,
        expires_at=str(item.expires_at),
        window_days=str(item.window_days),
        model_id_text=item.model_id,
        archived=f"{item.archived}",
        reviewer_text=truncate(item.reviewer, 80),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_topic_quota_views(items: list[WeightedTopicQuota]) -> list[WeightedTopicQuotaView]:
    views: list[WeightedTopicQuotaView] = []
    for item in items:
        views.append(to_weighted_topic_quota_view(item))
    return views


def sum_weighted_topic_quota_view(view: WeightedTopicQuotaView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_window_days = int(view.window_days)
    return float(parsed_expires_at) + float(parsed_window_days)


@dataclass
class WeightedTopicQuotaReport:
    """Totals of weighted topic quotas by locale."""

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


def build_weighted_topic_quota_report(
    title: str,
    items: list[WeightedTopicQuota],
    clock: Clock,
) -> WeightedTopicQuotaReport:
    groups: dict[str, list[WeightedTopicQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedTopicQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return WeightedTopicQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_topic_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def weighted_topic_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96504.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96504.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_schema_allocations_for_quota(items: list[SchemaAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_weighted_topic_quotas_from_allocation(items: list[SchemaAllocation]) -> list[WeightedTopicQuota]:
    out: list[WeightedTopicQuota] = []
    for item in items:
        derived = new_weighted_topic_quota(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def balance_weighted_topic_quota(item: WeightedTopicQuota) -> str:
    return classify_schema_allocation(item.weighted_load())
