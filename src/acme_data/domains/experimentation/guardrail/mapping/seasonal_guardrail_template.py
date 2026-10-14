"""Seasonal guardrail templates: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalGuardrailTemplateStatus(StrEnum):
    """Where a seasonal guardrail template is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalGuardrailTemplate:
    """A seasonal guardrail template. Its code is unique within a tenant."""

    code: str
    label: str
    archived: bool
    unit: str
    segment: str
    expires_at: int
    floor_value: float
    freshness_hours: int
    status: SeasonalGuardrailTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalGuardrailTemplateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalGuardrailTemplateStatus) -> bool:
        match self.status:
            case SeasonalGuardrailTemplateStatus.REQUESTED:
                return next_ == SeasonalGuardrailTemplateStatus.GRANTED or next_ == SeasonalGuardrailTemplateStatus.EXPIRED
            case SeasonalGuardrailTemplateStatus.GRANTED:
                match next_:
                    case SeasonalGuardrailTemplateStatus.EXPIRED:
                        return True
                return False
            case SeasonalGuardrailTemplateStatus.REVOKED:
                return next_ == SeasonalGuardrailTemplateStatus.EXPIRED
        return False

    def move_to(self, next_: SeasonalGuardrailTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal guardrail template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'seasonal guardrail template'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.expires_at) - self.floor_value, 2)

    def copy(self) -> SeasonalGuardrailTemplate:
        return SeasonalGuardrailTemplate(
            code=self.code,
            label=self.label,
            archived=self.archived,
            unit=self.unit,
            segment=self.segment,
            expires_at=self.expires_at,
            floor_value=self.floor_value,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_seasonal_guardrail_template(code: str, label: str) -> SeasonalGuardrailTemplate:
    """Starts a seasonal guardrail template in status requested."""
    return SeasonalGuardrailTemplate(
        code=code,
        label=label,
        archived=False,
        unit="",
        segment="",
        expires_at=0,
        floor_value=0.0,
        freshness_hours=0,
        status=SeasonalGuardrailTemplateStatus.REQUESTED,
    )


class SeasonalGuardrailTemplateRule(Protocol):
    """A rule a seasonal guardrail template must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalGuardrailTemplate) -> list[str]: ...


@dataclass
class SeasonalGuardrailTemplateCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalGuardrailTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalGuardrailTemplateUnitLengthRule:
    max_length: int

    def check(self, item: SeasonalGuardrailTemplate) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalGuardrailTemplateArchivedGuardRule:
    limit: int

    def check(self, item: SeasonalGuardrailTemplate) -> list[str]:
        if item.archived and item.expires_at > self.limit:
            return [f"expires at {item.expires_at} exceeds {self.limit} while archived"]
        return []


@dataclass
class SeasonalGuardrailTemplateValidator:
    """Runs every rule of a seasonal guardrail template."""

    rules: list[SeasonalGuardrailTemplateRule]

    def validate(self, item: SeasonalGuardrailTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalGuardrailTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalGuardrailTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_guardrail_template_validator() -> SeasonalGuardrailTemplateValidator:
    return SeasonalGuardrailTemplateValidator(
        rules=[SeasonalGuardrailTemplateCodeLengthRule(max_length=255), SeasonalGuardrailTemplateUnitLengthRule(max_length=120), SeasonalGuardrailTemplateArchivedGuardRule(limit=120)],
    )


class SeasonalGuardrailTemplateStore(Protocol):
    """Keeps seasonal guardrail templates by code."""

    def find(self, code: str) -> SeasonalGuardrailTemplate | None: ...

    def save(self, item: SeasonalGuardrailTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalGuardrailTemplate]: ...


@dataclass
class MemorySeasonalGuardrailTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalGuardrailTemplate]
    order: list[str]

    def find(self, code: str) -> SeasonalGuardrailTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalGuardrailTemplate) -> None:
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

    def list(self) -> list[SeasonalGuardrailTemplate]:
        out: list[SeasonalGuardrailTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_guardrail_template_store() -> SeasonalGuardrailTemplateStore:
    return MemorySeasonalGuardrailTemplateStore(items={}, order=[])


@dataclass
class CachedSeasonalGuardrailTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalGuardrailTemplateStore
    entries: dict[str, SeasonalGuardrailTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalGuardrailTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalGuardrailTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalGuardrailTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalGuardrailTemplate]:
        return self.inner.list()


def new_cached_seasonal_guardrail_template_store(
    inner: MemorySeasonalGuardrailTemplateStore,
    ttl: int,
    clock: Clock,
) -> SeasonalGuardrailTemplateStore:
    return CachedSeasonalGuardrailTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalGuardrailTemplateQuery:
    """Selects seasonal guardrail templates. Empty fields match all."""

    unit: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalGuardrailTemplate) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalGuardrailTemplate]) -> list[SeasonalGuardrailTemplate]:
        matched: list[SeasonalGuardrailTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_guardrail_templates(
    store: SeasonalGuardrailTemplateStore,
    query: SeasonalGuardrailTemplateQuery,
) -> list[SeasonalGuardrailTemplate]:
    return query.apply(store.list())


@dataclass
class SeasonalGuardrailTemplateView:
    """How screens and exports show a seasonal guardrail template."""

    code: str
    label: str
    archived_text: str
    unit: str
    segment_text: str
    expires_at_text: str
    floor_value: str
    freshness_hours: str
    status_label: str


def to_seasonal_guardrail_template_view(item: SeasonalGuardrailTemplate) -> SeasonalGuardrailTemplateView:
    return SeasonalGuardrailTemplateView(
        code=item.code,
        label=item.label,
        archived_text=f"{item.archived}",
        unit=item.unit,
        segment_text=item.segment,
        expires_at_text=str(item.expires_at),
        floor_value=format(item.floor_value, ".2f"),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_guardrail_template_views(
    items: list[SeasonalGuardrailTemplate],
) -> list[SeasonalGuardrailTemplateView]:
    views: list[SeasonalGuardrailTemplateView] = []
    for item in items:
        views.append(to_seasonal_guardrail_template_view(item))
    return views


def sum_seasonal_guardrail_template_view(view: SeasonalGuardrailTemplateView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_floor_value = float(view.floor_value)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_expires_at) + parsed_floor_value + float(parsed_freshness_hours)


@dataclass
class SeasonalGuardrailTemplateReport:
    """Totals of seasonal guardrail templates by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_seasonal_guardrail_template_report(
    title: str,
    items: list[SeasonalGuardrailTemplate],
    clock: Clock,
) -> SeasonalGuardrailTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalGuardrailTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_guardrail_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def classify_seasonal_guardrail_template(score: float) -> str:
    """Names the band a seasonal guardrail template score falls in."""
    if score < 2.4:
        return "ok"
    if score < 10.4:
        return "high"
    if score < 32.8:
        return "minimal"
    return "watch"


def seasonal_guardrail_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
