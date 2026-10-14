"""Audit groups: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AuditGroupStatus(StrEnum):
    """Where a audit group is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AuditGroup:
    """The record of a audit group and its current status."""

    code: str
    label: str
    margin: float
    owner_team: str
    starts_at: int
    reviewer: str
    ends_at: int
    threshold: float
    external_ref: str
    retries: int
    status: AuditGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditGroupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AuditGroupStatus) -> bool:
        match self.status:
            case AuditGroupStatus.PLANNED:
                match next_:
                    case AuditGroupStatus.SCHEDULED | AuditGroupStatus.IN_PROGRESS:
                        return True
                return False
            case AuditGroupStatus.SCHEDULED:
                return next_ == AuditGroupStatus.COMPLETED or next_ == AuditGroupStatus.CANCELLED
            case AuditGroupStatus.IN_PROGRESS:
                match next_:
                    case AuditGroupStatus.COMPLETED | AuditGroupStatus.CANCELLED:
                        return True
                return False
            case AuditGroupStatus.COMPLETED:
                return next_ == AuditGroupStatus.CANCELLED
        return False

    def move_to(self, next_: AuditGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_load(self) -> float:
        return round(float(self.ends_at) + self.threshold, 2)

    def copy(self) -> AuditGroup:
        return AuditGroup(
            code=self.code,
            label=self.label,
            margin=self.margin,
            owner_team=self.owner_team,
            starts_at=self.starts_at,
            reviewer=self.reviewer,
            ends_at=self.ends_at,
            threshold=self.threshold,
            external_ref=self.external_ref,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_audit_group(code: str, label: str) -> AuditGroup:
    """Starts a audit group in status planned."""
    return AuditGroup(
        code=code,
        label=label,
        margin=0.0,
        owner_team="",
        starts_at=0,
        reviewer="",
        ends_at=0,
        threshold=0.0,
        external_ref="",
        retries=0,
        status=AuditGroupStatus.PLANNED,
    )


class AuditGroupRule(Protocol):
    """A rule a audit group must pass. Check returns its problems, or none."""

    def check(self, item: AuditGroup) -> list[str]: ...


@dataclass
class AuditGroupCodePrefixRule:
    prefix: str

    def check(self, item: AuditGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AuditGroupLabelLengthRule:
    max_length: int

    def check(self, item: AuditGroup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditGroupAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: AuditGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is not allowed"]
        return []


@dataclass
class AuditGroupRequiredOwnerTeamRule:
    message: str

    def check(self, item: AuditGroup) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditGroupThresholdRangeRule:
    min: float
    max: float

    def check(self, item: AuditGroup) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AuditGroupValidator:
    """Runs every rule of a audit group."""

    rules: list[AuditGroupRule]

    def validate(self, item: AuditGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_group_validator() -> AuditGroupValidator:
    return AuditGroupValidator(
        rules=[AuditGroupCodePrefixRule(prefix="OPS"), AuditGroupLabelLengthRule(max_length=120), AuditGroupAllowedExternalRefRule(allowed=["legacy", "rolling"]), AuditGroupRequiredOwnerTeamRule(message="audit group needs a value"), AuditGroupThresholdRangeRule(min=2.3, max=1504.1)],
    )


class AuditGroupStore(Protocol):
    """Keeps audit groups by code."""

    def find(self, code: str) -> AuditGroup | None: ...

    def save(self, item: AuditGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditGroup]: ...


@dataclass
class MemoryAuditGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditGroup]
    order: list[str]

    def find(self, code: str) -> AuditGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditGroup) -> None:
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

    def list(self) -> list[AuditGroup]:
        out: list[AuditGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_group_store() -> AuditGroupStore:
    return MemoryAuditGroupStore(items={}, order=[])


@dataclass
class CachedAuditGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditGroupStore
    entries: dict[str, AuditGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditGroup]:
        return self.inner.list()


def new_cached_audit_group_store(inner: MemoryAuditGroupStore, ttl: int, clock: Clock) -> AuditGroupStore:
    return CachedAuditGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditGroupQuery:
    """Selects audit groups. Empty fields match all."""

    owner_team: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: AuditGroup) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditGroup]) -> list[AuditGroup]:
        matched: list[AuditGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_groups(store: AuditGroupStore, query: AuditGroupQuery) -> list[AuditGroup]:
    return query.apply(store.list())


class AuditGroupAdjuster(Protocol):
    """One step of the audit group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AuditGroup, value: float) -> float: ...


@dataclass
class AuditGroupRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: AuditGroup, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class FlaggedAuditGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AuditGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAuditGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AuditGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingAuditGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AuditGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapAuditGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AuditGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AuditGroupEngine:
    """Runs the audit group steps in order and keeps a trace of each."""

    steps: list[AuditGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AuditGroup) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AuditGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_audit_group_engine(flags: Registry) -> AuditGroupEngine:
    return AuditGroupEngine(
        steps=[AuditGroupRetriesOffsetAdjuster(weight=0.16), FlaggedAuditGroupAdjuster(flags=flags, flag="audit-group-regional", percent=-2.6), MinimumAuditGroupAdjuster(minimum=39.1), RoundingAuditGroupAdjuster(step=1.0), CapAuditGroupAdjuster(cap=37237.0)],
        trace=[],
        floor=0.3,
        ceiling=40938.7,
    )


@dataclass
class AuditGroupView:
    """How screens and exports show a audit group."""

    code: str
    label: str
    margin_text: str
    owner_team: str
    starts_at: str
    reviewer_text: str
    ends_at_text: str
    threshold: str
    external_ref: str
    retries: str
    status_label: str


def to_audit_group_view(item: AuditGroup) -> AuditGroupView:
    return AuditGroupView(
        code=item.code,
        label=item.label,
        margin_text=format(item.margin, ".2f"),
        owner_team=truncate(item.owner_team, 120),
        starts_at=str(item.starts_at),
        reviewer_text=item.reviewer,
        ends_at_text=str(item.ends_at),
        threshold=format(item.threshold, ".2f"),
        external_ref=item.external_ref,
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_audit_group_views(items: list[AuditGroup]) -> list[AuditGroupView]:
    views: list[AuditGroupView] = []
    for item in items:
        views.append(to_audit_group_view(item))
    return views


def sum_audit_group_view(view: AuditGroupView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_starts_at = int(view.starts_at)
    parsed_ends_at = int(view.ends_at_text)
    return parsed_margin + float(parsed_starts_at) + float(parsed_ends_at)


@dataclass
class AuditGroupReport:
    """Totals of audit groups by owner team."""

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


def build_audit_group_report(title: str, items: list[AuditGroup], clock: Clock) -> AuditGroupReport:
    groups: dict[str, list[AuditGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AuditGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return AuditGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def audit_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def classify_audit_group(score: float) -> str:
    """Names the band a audit group score falls in."""
    if score < 2.8:
        return "elevated"
    if score < 8.9:
        return "minimal"
    if score < 48.8:
        return "ok"
    if score < 97.3:
        return "high"
    return "watch"


def audit_group_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def audit_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19533.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19533.0:
            break
        spent += amount
        accepted += 1
    return accepted
