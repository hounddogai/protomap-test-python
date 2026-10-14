"""Audit notices: the record, its validation rules, stores, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.schedule.purpose_snapshot import (
    PurposeSnapshot,
    classify_purpose_snapshot,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AuditNoticeStatus(StrEnum):
    """Where a audit notice is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AuditNotice:
    """The record of a audit notice and its current status."""

    code: str
    title: str
    external_ref: str
    owner_team: str
    approved: bool
    freshness_hours: int
    ends_at: int
    expires_at: int
    status: AuditNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditNoticeStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AuditNoticeStatus) -> bool:
        match self.status:
            case AuditNoticeStatus.OPEN:
                return next_ == AuditNoticeStatus.REOPENED or next_ == AuditNoticeStatus.ARCHIVED
            case AuditNoticeStatus.IN_REVIEW:
                match next_:
                    case AuditNoticeStatus.RESOLVED | AuditNoticeStatus.ARCHIVED:
                        return True
                return False
            case AuditNoticeStatus.RESOLVED:
                match next_:
                    case AuditNoticeStatus.ARCHIVED:
                        return True
                return False
            case AuditNoticeStatus.REOPENED:
                match next_:
                    case AuditNoticeStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AuditNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'audit notice'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.freshness_hours) - float(self.expires_at), 2)

    def copy(self) -> AuditNotice:
        return AuditNotice(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            owner_team=self.owner_team,
            approved=self.approved,
            freshness_hours=self.freshness_hours,
            ends_at=self.ends_at,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_audit_notice(code: str, title: str) -> AuditNotice:
    """Starts a audit notice in status open."""
    return AuditNotice(
        code=code,
        title=title,
        external_ref="",
        owner_team="",
        approved=False,
        freshness_hours=0,
        ends_at=0,
        expires_at=0,
        status=AuditNoticeStatus.OPEN,
    )


class AuditNoticeRule(Protocol):
    """A rule a audit notice must pass. Check returns its problems, or none."""

    def check(self, item: AuditNotice) -> list[str]: ...


@dataclass
class AuditNoticeCodeLengthRule:
    max_length: int

    def check(self, item: AuditNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditNoticeRequiredOwnerTeamRule:
    message: str

    def check(self, item: AuditNotice) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditNoticeOwnerTeamLengthRule:
    max_length: int

    def check(self, item: AuditNotice) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditNoticeEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: AuditNotice) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class AuditNoticeApprovedGuardRule:
    limit: int

    def check(self, item: AuditNotice) -> list[str]:
        if item.approved and item.freshness_hours > self.limit:
            return [f"freshness hours {item.freshness_hours} exceeds {self.limit} while approved"]
        return []


@dataclass
class AuditNoticeValidator:
    """Runs every rule of a audit notice."""

    rules: list[AuditNoticeRule]

    def validate(self, item: AuditNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AuditNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_notice_validator() -> AuditNoticeValidator:
    return AuditNoticeValidator(
        rules=[AuditNoticeCodeLengthRule(max_length=3600), AuditNoticeRequiredOwnerTeamRule(message="audit notice needs this field"), AuditNoticeOwnerTeamLengthRule(max_length=80), AuditNoticeEndsAtRangeRule(min=32, max=120), AuditNoticeApprovedGuardRule(limit=64)],
    )


class AuditNoticeStore(Protocol):
    """Keeps audit notices by code."""

    def find(self, code: str) -> AuditNotice | None: ...

    def save(self, item: AuditNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditNotice]: ...


@dataclass
class MemoryAuditNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditNotice]
    order: list[str]

    def find(self, code: str) -> AuditNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditNotice) -> None:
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

    def list(self) -> list[AuditNotice]:
        out: list[AuditNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_notice_store() -> AuditNoticeStore:
    return MemoryAuditNoticeStore(items={}, order=[])


@dataclass
class CachedAuditNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditNoticeStore
    entries: dict[str, AuditNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditNotice]:
        return self.inner.list()


def new_cached_audit_notice_store(inner: MemoryAuditNoticeStore, ttl: int, clock: Clock) -> AuditNoticeStore:
    return CachedAuditNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditNoticeQuery:
    """Selects audit notices. Empty fields match all."""

    owner_team: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: AuditNotice) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditNotice]) -> list[AuditNotice]:
        matched: list[AuditNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_notices(store: AuditNoticeStore, query: AuditNoticeQuery) -> list[AuditNotice]:
    return query.apply(store.list())


@dataclass
class AuditNoticeView:
    """How screens and exports show a audit notice."""

    code_text: str
    title: str
    external_ref: str
    owner_team: str
    approved: str
    freshness_hours: str
    ends_at: str
    expires_at_text: str
    status_label: str


def to_audit_notice_view(item: AuditNotice) -> AuditNoticeView:
    return AuditNoticeView(
        code_text=truncate(item.code, 40),
        title=item.title,
        external_ref=item.external_ref,
        owner_team=item.owner_team,
        approved=f"{item.approved}",
        freshness_hours=str(item.freshness_hours),
        ends_at=str(item.ends_at),
        expires_at_text=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_audit_notice_views(items: list[AuditNotice]) -> list[AuditNoticeView]:
    views: list[AuditNoticeView] = []
    for item in items:
        views.append(to_audit_notice_view(item))
    return views


def sum_audit_notice_view(view: AuditNoticeView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_ends_at = int(view.ends_at)
    parsed_expires_at = int(view.expires_at_text)
    return float(parsed_freshness_hours) + float(parsed_ends_at) + float(parsed_expires_at)


@dataclass
class AuditNoticeReport:
    """Totals of audit notices by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_audit_notice_report(title: str, items: list[AuditNotice], clock: Clock) -> AuditNoticeReport:
    groups: dict[str, list[AuditNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AuditNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return AuditNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def audit_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_audit_notice(score: float) -> str:
    """Names the band a audit notice score falls in."""
    if score < 52.9:
        return "elevated"
    if score < 65.6:
        return "low"
    if score < 79.5:
        return "high"
    return "ok"


def summarize_purpose_snapshots_for_notice(items: list[PurposeSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_audit_notices_from_snapshot(items: list[PurposeSnapshot]) -> list[AuditNotice]:
    out: list[AuditNotice] = []
    for item in items:
        derived = new_audit_notice(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_audit_notice(item: AuditNotice) -> str:
    return classify_purpose_snapshot(item.effective_total())
