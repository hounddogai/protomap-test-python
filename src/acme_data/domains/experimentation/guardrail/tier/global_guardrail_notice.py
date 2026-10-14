"""Global guardrail notices: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.cycle.rolling_exposure_cycle import RollingExposureCycle
from acme_data.domains.experimentation.exposure.cycle.tiered_exposure_exception import (
    normalize_tiered_exposure_exception_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalGuardrailNoticeStatus(StrEnum):
    """Where a global guardrail notice is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalGuardrailNotice:
    """The record of a global guardrail notice and its current status."""

    code: str
    title: str
    category: str
    feature_name: str
    ends_at: int
    partition: str
    status: GlobalGuardrailNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalGuardrailNoticeStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalGuardrailNoticeStatus) -> bool:
        match self.status:
            case GlobalGuardrailNoticeStatus.REQUESTED:
                match next_:
                    case GlobalGuardrailNoticeStatus.GRANTED | GlobalGuardrailNoticeStatus.REVOKED:
                        return True
                return False
            case GlobalGuardrailNoticeStatus.GRANTED:
                match next_:
                    case GlobalGuardrailNoticeStatus.REVOKED:
                        return True
                return False
            case GlobalGuardrailNoticeStatus.REVOKED:
                match next_:
                    case GlobalGuardrailNoticeStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalGuardrailNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global guardrail notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'global guardrail notice'} {self.code}"

    def measured_value(self) -> float:
        return float(self.ends_at)

    def copy(self) -> GlobalGuardrailNotice:
        return GlobalGuardrailNotice(
            code=self.code,
            title=self.title,
            category=self.category,
            feature_name=self.feature_name,
            ends_at=self.ends_at,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_global_guardrail_notice(code: str, title: str) -> GlobalGuardrailNotice:
    """Starts a global guardrail notice in status requested."""
    return GlobalGuardrailNotice(
        code=code,
        title=title,
        category="",
        feature_name="",
        ends_at=0,
        partition="",
        status=GlobalGuardrailNoticeStatus.REQUESTED,
    )


class GlobalGuardrailNoticeRule(Protocol):
    """A rule a global guardrail notice must pass. Check returns its problems, or none."""

    def check(self, item: GlobalGuardrailNotice) -> list[str]: ...


@dataclass
class GlobalGuardrailNoticeCodeLengthRule:
    max_length: int

    def check(self, item: GlobalGuardrailNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalGuardrailNoticeAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: GlobalGuardrailNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is inconsistent"]
        return []


@dataclass
class GlobalGuardrailNoticeRequiredTitleRule:
    message: str

    def check(self, item: GlobalGuardrailNotice) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalGuardrailNoticeValidator:
    """Runs every rule of a global guardrail notice."""

    rules: list[GlobalGuardrailNoticeRule]

    def validate(self, item: GlobalGuardrailNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalGuardrailNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalGuardrailNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_guardrail_notice_validator() -> GlobalGuardrailNoticeValidator:
    return GlobalGuardrailNoticeValidator(
        rules=[GlobalGuardrailNoticeCodeLengthRule(max_length=80), GlobalGuardrailNoticeAllowedPartitionRule(allowed=["manual", "manual", "seasonal"]), GlobalGuardrailNoticeRequiredTitleRule(message="global guardrail notice needs a value")],
    )


class GlobalGuardrailNoticeStore(Protocol):
    """Keeps global guardrail notices by code."""

    def find(self, code: str) -> GlobalGuardrailNotice | None: ...

    def save(self, item: GlobalGuardrailNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalGuardrailNotice]: ...


@dataclass
class MemoryGlobalGuardrailNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalGuardrailNotice]
    order: list[str]

    def find(self, code: str) -> GlobalGuardrailNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalGuardrailNotice) -> None:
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

    def list(self) -> list[GlobalGuardrailNotice]:
        out: list[GlobalGuardrailNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_guardrail_notice_store() -> GlobalGuardrailNoticeStore:
    return MemoryGlobalGuardrailNoticeStore(items={}, order=[])


@dataclass
class CachedGlobalGuardrailNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalGuardrailNoticeStore
    entries: dict[str, GlobalGuardrailNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalGuardrailNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalGuardrailNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalGuardrailNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalGuardrailNotice]:
        return self.inner.list()


def new_cached_global_guardrail_notice_store(
    inner: MemoryGlobalGuardrailNoticeStore,
    ttl: int,
    clock: Clock,
) -> GlobalGuardrailNoticeStore:
    return CachedGlobalGuardrailNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalGuardrailNoticeQuery:
    """Selects global guardrail notices. Empty fields match all."""

    category: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalGuardrailNotice) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalGuardrailNotice]) -> list[GlobalGuardrailNotice]:
        matched: list[GlobalGuardrailNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_guardrail_notices(
    store: GlobalGuardrailNoticeStore,
    query: GlobalGuardrailNoticeQuery,
) -> list[GlobalGuardrailNotice]:
    return query.apply(store.list())


@dataclass
class GlobalGuardrailNoticeView:
    """How screens and exports show a global guardrail notice."""

    code: str
    title_text: str
    category_text: str
    feature_name_text: str
    ends_at: str
    partition: str
    status_label: str


def to_global_guardrail_notice_view(item: GlobalGuardrailNotice) -> GlobalGuardrailNoticeView:
    return GlobalGuardrailNoticeView(
        code=item.code,
        title_text=item.title,
        category_text=truncate(item.category, 64),
        feature_name_text=item.feature_name,
        ends_at=str(item.ends_at),
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_global_guardrail_notice_views(items: list[GlobalGuardrailNotice]) -> list[GlobalGuardrailNoticeView]:
    views: list[GlobalGuardrailNoticeView] = []
    for item in items:
        views.append(to_global_guardrail_notice_view(item))
    return views


def sum_global_guardrail_notice_view(view: GlobalGuardrailNoticeView) -> float:
    parsed_ends_at = int(view.ends_at)
    return float(parsed_ends_at)


@dataclass
class GlobalGuardrailNoticeReport:
    """Totals of global guardrail notices by category."""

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


def build_global_guardrail_notice_report(
    title: str,
    items: list[GlobalGuardrailNotice],
    clock: Clock,
) -> GlobalGuardrailNoticeReport:
    groups: dict[str, list[GlobalGuardrailNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalGuardrailNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return GlobalGuardrailNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_guardrail_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_global_guardrail_notice_code(code: str) -> str:
    """Puts a global guardrail notice code in its canonical GGN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GGN-"):
        return clean
    return f"GGN-{clean.replace(' ', '-')}"


def summarize_rolling_exposure_cycles_for_notice(items: list[RollingExposureCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_global_guardrail_notices_from_cycle(items: list[RollingExposureCycle]) -> list[GlobalGuardrailNotice]:
    out: list[GlobalGuardrailNotice] = []
    for item in items:
        derived = new_global_guardrail_notice(item.code + "-copy", item.label())
        out.append(derived)
    return out


def assign_global_guardrail_notice(item: GlobalGuardrailNotice) -> str:
    return normalize_tiered_exposure_exception_code(item.code)
