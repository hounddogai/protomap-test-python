"""Join path audits: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class JoinPathAuditStatus(StrEnum):
    """Where a join path audit is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class JoinPathAudit:
    """The record of a join path audit and its current status."""

    code: str
    label: str
    segment: str
    limit: int
    attributes: dict[str, str]
    freshness_hours: int
    status: JoinPathAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathAuditStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: JoinPathAuditStatus) -> bool:
        match self.status:
            case JoinPathAuditStatus.REQUESTED:
                match next_:
                    case JoinPathAuditStatus.GRANTED:
                        return True
                return False
            case JoinPathAuditStatus.GRANTED:
                match next_:
                    case JoinPathAuditStatus.REVOKED | JoinPathAuditStatus.EXPIRED:
                        return True
                return False
            case JoinPathAuditStatus.REVOKED:
                match next_:
                    case JoinPathAuditStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_total(self) -> float:
        return round(float(self.freshness_hours) * float(self.limit), 2)

    def copy(self) -> JoinPathAudit:
        return JoinPathAudit(
            code=self.code,
            label=self.label,
            segment=self.segment,
            limit=self.limit,
            attributes=self.attributes,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_join_path_audit(code: str, label: str) -> JoinPathAudit:
    """Starts a join path audit in status requested."""
    return JoinPathAudit(
        code=code,
        label=label,
        segment="",
        limit=0,
        attributes={},
        freshness_hours=0,
        status=JoinPathAuditStatus.REQUESTED,
    )


class JoinPathAuditRule(Protocol):
    """A rule a join path audit must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathAudit) -> list[str]: ...


@dataclass
class JoinPathAuditLimitRangeRule:
    min: int
    max: int

    def check(self, item: JoinPathAudit) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class JoinPathAuditRequiredCodeRule:
    message: str

    def check(self, item: JoinPathAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathAuditCodeLengthRule:
    max_length: int

    def check(self, item: JoinPathAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathAuditAllowedCodeRule:
    allowed: list[str]

    def check(self, item: JoinPathAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class JoinPathAuditCodePrefixRule:
    prefix: str

    def check(self, item: JoinPathAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class JoinPathAuditValidator:
    """Runs every rule of a join path audit."""

    rules: list[JoinPathAuditRule]

    def validate(self, item: JoinPathAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: JoinPathAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_audit_validator() -> JoinPathAuditValidator:
    return JoinPathAuditValidator(
        rules=[JoinPathAuditLimitRangeRule(min=64, max=64), JoinPathAuditRequiredCodeRule(message="join path audit needs this field"), JoinPathAuditCodeLengthRule(max_length=86400), JoinPathAuditAllowedCodeRule(allowed=[]), JoinPathAuditCodePrefixRule(prefix="X")],
    )


class JoinPathAuditStore(Protocol):
    """Keeps join path audits by code."""

    def find(self, code: str) -> JoinPathAudit | None: ...

    def save(self, item: JoinPathAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathAudit]: ...


@dataclass
class MemoryJoinPathAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathAudit]
    order: list[str]

    def find(self, code: str) -> JoinPathAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathAudit) -> None:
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

    def list(self) -> list[JoinPathAudit]:
        out: list[JoinPathAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_audit_store() -> JoinPathAuditStore:
    return MemoryJoinPathAuditStore(items={}, order=[])


@dataclass
class CachedJoinPathAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathAuditStore
    entries: dict[str, JoinPathAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathAudit]:
        return self.inner.list()


def new_cached_join_path_audit_store(inner: MemoryJoinPathAuditStore, ttl: int, clock: Clock) -> JoinPathAuditStore:
    return CachedJoinPathAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathAuditQuery:
    """Selects join path audits. Empty fields match all."""

    segment: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathAudit) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathAudit]) -> list[JoinPathAudit]:
        matched: list[JoinPathAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_audits(store: JoinPathAuditStore, query: JoinPathAuditQuery) -> list[JoinPathAudit]:
    return query.apply(store.list())


class JoinPathAuditFactor(Protocol):
    """One step of the join path audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathAudit, value: float) -> float: ...


@dataclass
class SegmentJoinPathAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: JoinPathAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumJoinPathAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: JoinPathAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedJoinPathAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: JoinPathAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class JoinPathAuditLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: JoinPathAudit, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class RoundingJoinPathAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: JoinPathAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class JoinPathAuditEngine:
    """Runs the join path audit steps in order and keeps a trace of each."""

    steps: list[JoinPathAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: JoinPathAudit) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[JoinPathAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_join_path_audit_engine(flags: Registry) -> JoinPathAuditEngine:
    return JoinPathAuditEngine(
        steps=[SegmentJoinPathAuditAdjuster(factors={"west": 1.31, "central": 0.77, "east": 1.17}), MinimumJoinPathAuditAdjuster(minimum=0.8), FlaggedJoinPathAuditAdjuster(flags=flags, flag="join-path-audit-batched", percent=4.1), JoinPathAuditLimitOffsetAdjuster(weight=0.46), RoundingJoinPathAuditAdjuster(step=0.25)],
        trace=[],
        floor=2.2,
        ceiling=6036.0,
    )


@dataclass
class JoinPathAuditReport:
    """Totals of join path audits by segment."""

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


def build_join_path_audit_report(title: str, items: list[JoinPathAudit], clock: Clock) -> JoinPathAuditReport:
    groups: dict[str, list[JoinPathAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[JoinPathAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return JoinPathAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_join_path_audit(score: float) -> str:
    """Names the band a join path audit score falls in."""
    if score < 17.0:
        return "elevated"
    if score < 55.1:
        return "high"
    if score < 80.3:
        return "ok"
    if score < 89.1:
        return "minimal"
    return "low"


def join_path_audit_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def join_path_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.63
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
