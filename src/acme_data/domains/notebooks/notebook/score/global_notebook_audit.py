"""Global notebook audits: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalNotebookAuditStatus(StrEnum):
    """Where a global notebook audit is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalNotebookAudit:
    """The record of a global notebook audit and its current status."""

    code: str
    label: str
    model_id: str
    archived: bool
    channel: str
    notes: str
    feature_name: str
    floor_value: float
    status: GlobalNotebookAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalNotebookAuditStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalNotebookAuditStatus) -> bool:
        match self.status:
            case GlobalNotebookAuditStatus.IDLE:
                return next_ == GlobalNotebookAuditStatus.DRAINING
            case GlobalNotebookAuditStatus.WARMING:
                return next_ == GlobalNotebookAuditStatus.READY or next_ == GlobalNotebookAuditStatus.STOPPED
            case GlobalNotebookAuditStatus.READY:
                match next_:
                    case GlobalNotebookAuditStatus.STOPPED:
                        return True
                return False
            case GlobalNotebookAuditStatus.DRAINING:
                match next_:
                    case GlobalNotebookAuditStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalNotebookAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global notebook audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return self.floor_value

    def copy(self) -> GlobalNotebookAudit:
        return GlobalNotebookAudit(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            archived=self.archived,
            channel=self.channel,
            notes=self.notes,
            feature_name=self.feature_name,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_global_notebook_audit(code: str, label: str) -> GlobalNotebookAudit:
    """Starts a global notebook audit in status idle."""
    return GlobalNotebookAudit(
        code=code,
        label=label,
        model_id="",
        archived=False,
        channel="",
        notes="",
        feature_name="",
        floor_value=0.0,
        status=GlobalNotebookAuditStatus.IDLE,
    )


class GlobalNotebookAuditRule(Protocol):
    """A rule a global notebook audit must pass. Check returns its problems, or none."""

    def check(self, item: GlobalNotebookAudit) -> list[str]: ...


@dataclass
class GlobalNotebookAuditFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: GlobalNotebookAudit) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalNotebookAuditArchivedGuardRule:
    limit: float

    def check(self, item: GlobalNotebookAudit) -> list[str]:
        if item.archived and item.floor_value > self.limit:
            return [f"floor value {item.floor_value} exceeds {self.limit} while archived"]
        return []


@dataclass
class GlobalNotebookAuditRequiredChannelRule:
    message: str

    def check(self, item: GlobalNotebookAudit) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalNotebookAuditCodeLengthRule:
    max_length: int

    def check(self, item: GlobalNotebookAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalNotebookAuditRequiredCodeRule:
    message: str

    def check(self, item: GlobalNotebookAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalNotebookAuditRequiredLabelRule:
    message: str

    def check(self, item: GlobalNotebookAudit) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalNotebookAuditValidator:
    """Runs every rule of a global notebook audit."""

    rules: list[GlobalNotebookAuditRule]

    def validate(self, item: GlobalNotebookAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalNotebookAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalNotebookAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_notebook_audit_validator() -> GlobalNotebookAuditValidator:
    return GlobalNotebookAuditValidator(
        rules=[GlobalNotebookAuditFloorValueRangeRule(min=9.9, max=3759.7), GlobalNotebookAuditArchivedGuardRule(limit=0.5), GlobalNotebookAuditRequiredChannelRule(message="global notebook audit needs a value"), GlobalNotebookAuditCodeLengthRule(max_length=86400), GlobalNotebookAuditRequiredCodeRule(message="global notebook audit needs this field"), GlobalNotebookAuditRequiredLabelRule(message="global notebook audit needs an entry")],
    )


class GlobalNotebookAuditStore(Protocol):
    """Keeps global notebook audits by code."""

    def find(self, code: str) -> GlobalNotebookAudit | None: ...

    def save(self, item: GlobalNotebookAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalNotebookAudit]: ...


@dataclass
class MemoryGlobalNotebookAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalNotebookAudit]
    order: list[str]

    def find(self, code: str) -> GlobalNotebookAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalNotebookAudit) -> None:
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

    def list(self) -> list[GlobalNotebookAudit]:
        out: list[GlobalNotebookAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_notebook_audit_store() -> GlobalNotebookAuditStore:
    return MemoryGlobalNotebookAuditStore(items={}, order=[])


@dataclass
class CachedGlobalNotebookAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalNotebookAuditStore
    entries: dict[str, GlobalNotebookAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalNotebookAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalNotebookAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalNotebookAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalNotebookAudit]:
        return self.inner.list()


def new_cached_global_notebook_audit_store(
    inner: MemoryGlobalNotebookAuditStore,
    ttl: int,
    clock: Clock,
) -> GlobalNotebookAuditStore:
    return CachedGlobalNotebookAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalNotebookAuditQuery:
    """Selects global notebook audits. Empty fields match all."""

    channel: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalNotebookAudit) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalNotebookAudit]) -> list[GlobalNotebookAudit]:
        matched: list[GlobalNotebookAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_notebook_audits(
    store: GlobalNotebookAuditStore,
    query: GlobalNotebookAuditQuery,
) -> list[GlobalNotebookAudit]:
    return query.apply(store.list())


class GlobalNotebookAuditModifier(Protocol):
    """One step of the global notebook audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalNotebookAudit, value: float) -> float: ...


@dataclass
class PercentGlobalNotebookAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalNotebookAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedGlobalNotebookAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalNotebookAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalNotebookAuditFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: GlobalNotebookAudit, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class ChannelGlobalNotebookAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: GlobalNotebookAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingGlobalNotebookAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalNotebookAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalNotebookAuditEngine:
    """Runs the global notebook audit steps in order and keeps a trace of each."""

    steps: list[GlobalNotebookAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalNotebookAudit) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalNotebookAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_notebook_audit_engine(flags: Registry) -> GlobalNotebookAuditEngine:
    return GlobalNotebookAuditEngine(
        steps=[PercentGlobalNotebookAuditAdjuster(percent=-18.6), FlaggedGlobalNotebookAuditAdjuster(flags=flags, flag="global-notebook-audit-capped", percent=-6.5), GlobalNotebookAuditFloorValueOffsetAdjuster(weight=0.23), ChannelGlobalNotebookAuditAdjuster(factors={"north": 0.96, "central": 0.96, "south": 1.28}), RoundingGlobalNotebookAuditAdjuster(step=1.0)],
        trace=[],
        floor=1.3,
        ceiling=27729.0,
    )


@dataclass
class GlobalNotebookAuditReport:
    """Totals of global notebook audits by channel."""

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


def build_global_notebook_audit_report(
    title: str,
    items: list[GlobalNotebookAudit],
    clock: Clock,
) -> GlobalNotebookAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalNotebookAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_global_notebook_audit_code(code: str) -> str:
    """Puts a global notebook audit code in its canonical GNA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GNA-"):
        return clean
    return f"GNA-{clean.replace(' ', '-')}"


def global_notebook_audit_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def global_notebook_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_global_notebook_audit(score: float) -> str:
    """Names the band a global notebook audit score falls in."""
    if score < 8.3:
        return "critical"
    if score < 34.5:
        return "watch"
    if score < 51.5:
        return "elevated"
    return "low"
