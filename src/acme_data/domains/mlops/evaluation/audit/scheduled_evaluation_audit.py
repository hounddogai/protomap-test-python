"""Scheduled evaluation audits: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledEvaluationAuditStatus(StrEnum):
    """Where a scheduled evaluation audit is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledEvaluationAudit:
    """One scheduled evaluation audit, with what the planners need to act on it."""

    code: str
    name: str
    tags: list[str]
    limit: int
    bytes_scanned: int
    checksum: str
    expires_at: int
    owner_team: str
    ratio: float
    batch_size: int
    model_id: str
    status: ScheduledEvaluationAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledEvaluationAuditStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledEvaluationAuditStatus) -> bool:
        match self.status:
            case ScheduledEvaluationAuditStatus.PROPOSED:
                match next_:
                    case ScheduledEvaluationAuditStatus.WITHDRAWN:
                        return True
                return False
            case ScheduledEvaluationAuditStatus.APPROVED:
                match next_:
                    case ScheduledEvaluationAuditStatus.WITHDRAWN:
                        return True
                return False
            case ScheduledEvaluationAuditStatus.REJECTED:
                match next_:
                    case ScheduledEvaluationAuditStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledEvaluationAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled evaluation audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled evaluation audit'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_volume(self) -> float:
        return round(float(self.limit) * float(self.bytes_scanned), 2)

    def copy(self) -> ScheduledEvaluationAudit:
        return ScheduledEvaluationAudit(
            code=self.code,
            name=self.name,
            tags=self.tags,
            limit=self.limit,
            bytes_scanned=self.bytes_scanned,
            checksum=self.checksum,
            expires_at=self.expires_at,
            owner_team=self.owner_team,
            ratio=self.ratio,
            batch_size=self.batch_size,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_scheduled_evaluation_audit(code: str, name: str) -> ScheduledEvaluationAudit:
    """Starts a scheduled evaluation audit in status proposed."""
    return ScheduledEvaluationAudit(
        code=code,
        name=name,
        tags=[],
        limit=0,
        bytes_scanned=0,
        checksum="",
        expires_at=0,
        owner_team="",
        ratio=0.0,
        batch_size=0,
        model_id="",
        status=ScheduledEvaluationAuditStatus.PROPOSED,
    )


class ScheduledEvaluationAuditRule(Protocol):
    """A rule a scheduled evaluation audit must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledEvaluationAudit) -> list[str]: ...


@dataclass
class ScheduledEvaluationAuditBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledEvaluationAudit) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledEvaluationAuditAllowedNameRule:
    allowed: list[str]

    def check(self, item: ScheduledEvaluationAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class ScheduledEvaluationAuditNameLengthRule:
    max_length: int

    def check(self, item: ScheduledEvaluationAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledEvaluationAuditRequiredCodeRule:
    message: str

    def check(self, item: ScheduledEvaluationAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledEvaluationAuditChecksumLengthRule:
    max_length: int

    def check(self, item: ScheduledEvaluationAudit) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledEvaluationAuditValidator:
    """Runs every rule of a scheduled evaluation audit."""

    rules: list[ScheduledEvaluationAuditRule]

    def validate(self, item: ScheduledEvaluationAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledEvaluationAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledEvaluationAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_evaluation_audit_validator() -> ScheduledEvaluationAuditValidator:
    return ScheduledEvaluationAuditValidator(
        rules=[ScheduledEvaluationAuditBytesScannedRangeRule(min=80, max=3600), ScheduledEvaluationAuditAllowedNameRule(allowed=["default"]), ScheduledEvaluationAuditNameLengthRule(max_length=120), ScheduledEvaluationAuditRequiredCodeRule(message="scheduled evaluation audit needs an entry"), ScheduledEvaluationAuditChecksumLengthRule(max_length=16)],
    )


class ScheduledEvaluationAuditStore(Protocol):
    """Keeps scheduled evaluation audits by code."""

    def find(self, code: str) -> ScheduledEvaluationAudit | None: ...

    def save(self, item: ScheduledEvaluationAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledEvaluationAudit]: ...


@dataclass
class MemoryScheduledEvaluationAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledEvaluationAudit]
    order: list[str]

    def find(self, code: str) -> ScheduledEvaluationAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledEvaluationAudit) -> None:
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

    def list(self) -> list[ScheduledEvaluationAudit]:
        out: list[ScheduledEvaluationAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_evaluation_audit_store() -> ScheduledEvaluationAuditStore:
    return MemoryScheduledEvaluationAuditStore(items={}, order=[])


@dataclass
class CachedScheduledEvaluationAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledEvaluationAuditStore
    entries: dict[str, ScheduledEvaluationAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledEvaluationAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledEvaluationAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledEvaluationAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledEvaluationAudit]:
        return self.inner.list()


def new_cached_scheduled_evaluation_audit_store(
    inner: MemoryScheduledEvaluationAuditStore,
    ttl: int,
    clock: Clock,
) -> ScheduledEvaluationAuditStore:
    return CachedScheduledEvaluationAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledEvaluationAuditQuery:
    """Selects scheduled evaluation audits. Empty fields match all."""

    owner_team: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledEvaluationAudit) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledEvaluationAudit]) -> list[ScheduledEvaluationAudit]:
        matched: list[ScheduledEvaluationAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_evaluation_audits(
    store: ScheduledEvaluationAuditStore,
    query: ScheduledEvaluationAuditQuery,
) -> list[ScheduledEvaluationAudit]:
    return query.apply(store.list())


class ScheduledEvaluationAuditModifier(Protocol):
    """One step of the scheduled evaluation audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledEvaluationAudit, value: float) -> float: ...


@dataclass
class RoundingScheduledEvaluationAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledEvaluationAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamScheduledEvaluationAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ScheduledEvaluationAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredScheduledEvaluationAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledEvaluationAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentScheduledEvaluationAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledEvaluationAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledEvaluationAuditEngine:
    """Runs the scheduled evaluation audit steps in order and keeps a trace of each."""

    steps: list[ScheduledEvaluationAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledEvaluationAudit) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledEvaluationAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_evaluation_audit_engine() -> ScheduledEvaluationAuditEngine:
    return ScheduledEvaluationAuditEngine(
        steps=[RoundingScheduledEvaluationAuditAdjuster(step=0.25), OwnerTeamScheduledEvaluationAuditAdjuster(factors={"online": 0.78}), TieredScheduledEvaluationAuditAdjuster(bounds=[5068.0, 6314.0], rates=[1.0, 0.9]), PercentScheduledEvaluationAuditAdjuster(percent=-19.9)],
        trace=[],
        floor=0.9,
        ceiling=86742.6,
    )


@dataclass
class ScheduledEvaluationAuditView:
    """How screens and exports show a scheduled evaluation audit."""

    code: str
    name_text: str
    limit_text: str
    bytes_scanned: str
    checksum_text: str
    expires_at: str
    owner_team: str
    ratio: str
    batch_size: str
    model_id: str
    status_label: str


def to_scheduled_evaluation_audit_view(item: ScheduledEvaluationAudit) -> ScheduledEvaluationAuditView:
    return ScheduledEvaluationAuditView(
        code=truncate(item.code, 40),
        name_text=item.name,
        limit_text=str(item.limit),
        bytes_scanned=str(item.bytes_scanned),
        checksum_text=item.checksum,
        expires_at=str(item.expires_at),
        owner_team=item.owner_team,
        ratio=format(item.ratio, ".2f"),
        batch_size=str(item.batch_size),
        model_id=truncate(item.model_id, 120),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_evaluation_audit_views(
    items: list[ScheduledEvaluationAudit],
) -> list[ScheduledEvaluationAuditView]:
    views: list[ScheduledEvaluationAuditView] = []
    for item in items:
        views.append(to_scheduled_evaluation_audit_view(item))
    return views


def sum_scheduled_evaluation_audit_view(view: ScheduledEvaluationAuditView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_expires_at = int(view.expires_at)
    return float(parsed_limit) + float(parsed_bytes_scanned) + float(parsed_expires_at)


@dataclass
class ScheduledEvaluationAuditReport:
    """Totals of scheduled evaluation audits by owner team."""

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


def build_scheduled_evaluation_audit_report(
    title: str,
    items: list[ScheduledEvaluationAudit],
    clock: Clock,
) -> ScheduledEvaluationAuditReport:
    groups: dict[str, list[ScheduledEvaluationAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledEvaluationAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return ScheduledEvaluationAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_scheduled_evaluation_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-evaluation-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_scheduled_evaluation_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_evaluation_audit_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_scheduled_evaluation_audit(score: float) -> str:
    """Names the band a scheduled evaluation audit score falls in."""
    if score < 1.0:
        return "watch"
    if score < 19.5:
        return "low"
    if score < 82.1:
        return "ok"
    return "minimal"
