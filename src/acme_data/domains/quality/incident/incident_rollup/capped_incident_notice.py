"""Capped incident notices: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedIncidentNoticeStatus(StrEnum):
    """Where a capped incident notice is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedIncidentNotice:
    """The record of a capped incident notice and its current status."""

    code: str
    label: str
    margin: float
    drift: float
    attributes: dict[str, str]
    segment: str
    job_id: str
    visible: bool
    maximum: float
    schema_version: int
    column: str
    status: CappedIncidentNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedIncidentNoticeStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedIncidentNoticeStatus) -> bool:
        match self.status:
            case CappedIncidentNoticeStatus.DRAFT:
                return next_ == CappedIncidentNoticeStatus.ACTIVE or next_ == CappedIncidentNoticeStatus.CLOSED
            case CappedIncidentNoticeStatus.PENDING:
                return next_ == CappedIncidentNoticeStatus.SUSPENDED
            case CappedIncidentNoticeStatus.ACTIVE:
                return next_ == CappedIncidentNoticeStatus.SUSPENDED
            case CappedIncidentNoticeStatus.SUSPENDED:
                match next_:
                    case CappedIncidentNoticeStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedIncidentNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped incident notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'capped incident notice'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_load(self) -> float:
        return round(self.drift - float(self.schema_version), 2)

    def copy(self) -> CappedIncidentNotice:
        return CappedIncidentNotice(
            code=self.code,
            label=self.label,
            margin=self.margin,
            drift=self.drift,
            attributes=self.attributes,
            segment=self.segment,
            job_id=self.job_id,
            visible=self.visible,
            maximum=self.maximum,
            schema_version=self.schema_version,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_capped_incident_notice(code: str, label: str) -> CappedIncidentNotice:
    """Starts a capped incident notice in status draft."""
    return CappedIncidentNotice(
        code=code,
        label=label,
        margin=0.0,
        drift=0.0,
        attributes={},
        segment="",
        job_id="",
        visible=False,
        maximum=0.0,
        schema_version=0,
        column="",
        status=CappedIncidentNoticeStatus.DRAFT,
    )


class CappedIncidentNoticeRule(Protocol):
    """A rule a capped incident notice must pass. Check returns its problems, or none."""

    def check(self, item: CappedIncidentNotice) -> list[str]: ...


@dataclass
class CappedIncidentNoticeLabelLengthRule:
    max_length: int

    def check(self, item: CappedIncidentNotice) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedIncidentNoticeAllowedColumnRule:
    allowed: list[str]

    def check(self, item: CappedIncidentNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is inconsistent"]
        return []


@dataclass
class CappedIncidentNoticeJobIdLengthRule:
    max_length: int

    def check(self, item: CappedIncidentNotice) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedIncidentNoticeSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: CappedIncidentNotice) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class CappedIncidentNoticeValidator:
    """Runs every rule of a capped incident notice."""

    rules: list[CappedIncidentNoticeRule]

    def validate(self, item: CappedIncidentNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedIncidentNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedIncidentNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_incident_notice_validator() -> CappedIncidentNoticeValidator:
    return CappedIncidentNoticeValidator(
        rules=[CappedIncidentNoticeLabelLengthRule(max_length=16), CappedIncidentNoticeAllowedColumnRule(allowed=["global"]), CappedIncidentNoticeJobIdLengthRule(max_length=120), CappedIncidentNoticeSchemaVersionRangeRule(min=80, max=80)],
    )


class CappedIncidentNoticeStore(Protocol):
    """Keeps capped incident notices by code."""

    def find(self, code: str) -> CappedIncidentNotice | None: ...

    def save(self, item: CappedIncidentNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedIncidentNotice]: ...


@dataclass
class MemoryCappedIncidentNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedIncidentNotice]
    order: list[str]

    def find(self, code: str) -> CappedIncidentNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedIncidentNotice) -> None:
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

    def list(self) -> list[CappedIncidentNotice]:
        out: list[CappedIncidentNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_incident_notice_store() -> CappedIncidentNoticeStore:
    return MemoryCappedIncidentNoticeStore(items={}, order=[])


@dataclass
class CachedCappedIncidentNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedIncidentNoticeStore
    entries: dict[str, CappedIncidentNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedIncidentNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedIncidentNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedIncidentNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedIncidentNotice]:
        return self.inner.list()


def new_cached_capped_incident_notice_store(
    inner: MemoryCappedIncidentNoticeStore,
    ttl: int,
    clock: Clock,
) -> CappedIncidentNoticeStore:
    return CachedCappedIncidentNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedIncidentNoticeQuery:
    """Selects capped incident notices. Empty fields match all."""

    segment: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedIncidentNotice) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedIncidentNotice]) -> list[CappedIncidentNotice]:
        matched: list[CappedIncidentNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_incident_notices(
    store: CappedIncidentNoticeStore,
    query: CappedIncidentNoticeQuery,
) -> list[CappedIncidentNotice]:
    return query.apply(store.list())


@dataclass
class CappedIncidentNoticeView:
    """How screens and exports show a capped incident notice."""

    code_text: str
    label: str
    margin: str
    drift_text: str
    segment: str
    job_id: str
    visible_text: str
    maximum: str
    schema_version_text: str
    column_text: str
    status_label: str


def to_capped_incident_notice_view(item: CappedIncidentNotice) -> CappedIncidentNoticeView:
    return CappedIncidentNoticeView(
        code_text=truncate(item.code, 40),
        label=item.label,
        margin=format(item.margin, ".2f"),
        drift_text=format(item.drift, ".2f"),
        segment=truncate(item.segment, 64),
        job_id=truncate(item.job_id, 64),
        visible_text=f"{item.visible}",
        maximum=format(item.maximum, ".2f"),
        schema_version_text=str(item.schema_version),
        column_text=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_capped_incident_notice_views(items: list[CappedIncidentNotice]) -> list[CappedIncidentNoticeView]:
    views: list[CappedIncidentNoticeView] = []
    for item in items:
        views.append(to_capped_incident_notice_view(item))
    return views


def sum_capped_incident_notice_view(view: CappedIncidentNoticeView) -> float:
    parsed_margin = float(view.margin)
    parsed_drift = float(view.drift_text)
    parsed_maximum = float(view.maximum)
    return parsed_margin + parsed_drift + parsed_maximum


@dataclass
class CappedIncidentNoticeReport:
    """Totals of capped incident notices by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_capped_incident_notice_report(
    title: str,
    items: list[CappedIncidentNotice],
    clock: Clock,
) -> CappedIncidentNoticeReport:
    groups: dict[str, list[CappedIncidentNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedIncidentNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return CappedIncidentNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_incident_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def capped_incident_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.55
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_capped_incident_notice(score: float) -> str:
    """Names the band a capped incident notice score falls in."""
    if score < 11.0:
        return "medium"
    if score < 43.0:
        return "low"
    return "critical"
