"""Manual dimension audits: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualDimensionAuditStatus(StrEnum):
    """Where a manual dimension audit is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualDimensionAudit:
    """A manual dimension audit. Its code is unique within a tenant."""

    code: str
    label: str
    channel: str
    limit: int
    ratio: float
    priority: int
    status: ManualDimensionAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualDimensionAuditStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualDimensionAuditStatus) -> bool:
        match self.status:
            case ManualDimensionAuditStatus.IDLE:
                match next_:
                    case ManualDimensionAuditStatus.READY | ManualDimensionAuditStatus.STOPPED:
                        return True
                return False
            case ManualDimensionAuditStatus.WARMING:
                match next_:
                    case ManualDimensionAuditStatus.READY | ManualDimensionAuditStatus.DRAINING:
                        return True
                return False
            case ManualDimensionAuditStatus.READY:
                return next_ == ManualDimensionAuditStatus.DRAINING or next_ == ManualDimensionAuditStatus.STOPPED
            case ManualDimensionAuditStatus.DRAINING:
                return next_ == ManualDimensionAuditStatus.STOPPED
        return False

    def move_to(self, next_: ManualDimensionAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual dimension audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_total(self) -> float:
        return round(float(self.limit) * float(self.priority), 2)

    def copy(self) -> ManualDimensionAudit:
        return ManualDimensionAudit(
            code=self.code,
            label=self.label,
            channel=self.channel,
            limit=self.limit,
            ratio=self.ratio,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_manual_dimension_audit(code: str, label: str) -> ManualDimensionAudit:
    """Starts a manual dimension audit in status idle."""
    return ManualDimensionAudit(
        code=code,
        label=label,
        channel="",
        limit=0,
        ratio=0.0,
        priority=0,
        status=ManualDimensionAuditStatus.IDLE,
    )


class ManualDimensionAuditRule(Protocol):
    """A rule a manual dimension audit must pass. Check returns its problems, or none."""

    def check(self, item: ManualDimensionAudit) -> list[str]: ...


@dataclass
class ManualDimensionAuditChannelLengthRule:
    max_length: int

    def check(self, item: ManualDimensionAudit) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualDimensionAuditLabelLengthRule:
    max_length: int

    def check(self, item: ManualDimensionAudit) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualDimensionAuditAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ManualDimensionAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is not allowed"]
        return []


@dataclass
class ManualDimensionAuditValidator:
    """Runs every rule of a manual dimension audit."""

    rules: list[ManualDimensionAuditRule]

    def validate(self, item: ManualDimensionAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualDimensionAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualDimensionAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_dimension_audit_validator() -> ManualDimensionAuditValidator:
    return ManualDimensionAuditValidator(
        rules=[ManualDimensionAuditChannelLengthRule(max_length=1000), ManualDimensionAuditLabelLengthRule(max_length=120), ManualDimensionAuditAllowedLabelRule(allowed=["seasonal", "global", "batched"])],
    )


class ManualDimensionAuditStore(Protocol):
    """Keeps manual dimension audits by code."""

    def find(self, code: str) -> ManualDimensionAudit | None: ...

    def save(self, item: ManualDimensionAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualDimensionAudit]: ...


@dataclass
class MemoryManualDimensionAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualDimensionAudit]
    order: list[str]

    def find(self, code: str) -> ManualDimensionAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualDimensionAudit) -> None:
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

    def list(self) -> list[ManualDimensionAudit]:
        out: list[ManualDimensionAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_dimension_audit_store() -> ManualDimensionAuditStore:
    return MemoryManualDimensionAuditStore(items={}, order=[])


@dataclass
class CachedManualDimensionAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualDimensionAuditStore
    entries: dict[str, ManualDimensionAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualDimensionAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualDimensionAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualDimensionAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualDimensionAudit]:
        return self.inner.list()


def new_cached_manual_dimension_audit_store(
    inner: MemoryManualDimensionAuditStore,
    ttl: int,
    clock: Clock,
) -> ManualDimensionAuditStore:
    return CachedManualDimensionAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualDimensionAuditQuery:
    """Selects manual dimension audits. Empty fields match all."""

    channel: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualDimensionAudit) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualDimensionAudit]) -> list[ManualDimensionAudit]:
        matched: list[ManualDimensionAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_dimension_audits(
    store: ManualDimensionAuditStore,
    query: ManualDimensionAuditQuery,
) -> list[ManualDimensionAudit]:
    return query.apply(store.list())


class ManualDimensionAuditStep(Protocol):
    """One step of the manual dimension audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualDimensionAudit, value: float) -> float: ...


@dataclass
class TieredManualDimensionAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualDimensionAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapManualDimensionAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualDimensionAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentManualDimensionAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualDimensionAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelManualDimensionAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: ManualDimensionAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingManualDimensionAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualDimensionAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualDimensionAuditPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: ManualDimensionAudit, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class ManualDimensionAuditEngine:
    """Runs the manual dimension audit steps in order and keeps a trace of each."""

    steps: list[ManualDimensionAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualDimensionAudit) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[ManualDimensionAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_dimension_audit_engine() -> ManualDimensionAuditEngine:
    return ManualDimensionAuditEngine(
        steps=[TieredManualDimensionAuditAdjuster(bounds=[3430.0, 7106.0], rates=[0.8, 0.88]), CapManualDimensionAuditAdjuster(cap=34806.0), PercentManualDimensionAuditAdjuster(percent=-23.8), ChannelManualDimensionAuditAdjuster(factors={"online": 0.86}), RoundingManualDimensionAuditAdjuster(step=5.0), ManualDimensionAuditPriorityOffsetAdjuster(weight=1.06)],
        trace=[],
        floor=1.1,
        ceiling=16359.0,
    )


@dataclass
class ManualDimensionAuditView:
    """How screens and exports show a manual dimension audit."""

    code: str
    label_text: str
    channel: str
    limit: str
    ratio: str
    priority: str
    status_label: str


def to_manual_dimension_audit_view(item: ManualDimensionAudit) -> ManualDimensionAuditView:
    return ManualDimensionAuditView(
        code=item.code,
        label_text=item.label,
        channel=item.channel,
        limit=str(item.limit),
        ratio=format(item.ratio, ".2f"),
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_manual_dimension_audit_views(items: list[ManualDimensionAudit]) -> list[ManualDimensionAuditView]:
    views: list[ManualDimensionAuditView] = []
    for item in items:
        views.append(to_manual_dimension_audit_view(item))
    return views


def sum_manual_dimension_audit_view(view: ManualDimensionAuditView) -> float:
    parsed_limit = int(view.limit)
    parsed_ratio = float(view.ratio)
    parsed_priority = int(view.priority)
    return float(parsed_limit) + parsed_ratio + float(parsed_priority)


@dataclass
class ManualDimensionAuditReport:
    """Totals of manual dimension audits by channel."""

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


def build_manual_dimension_audit_report(
    title: str,
    items: list[ManualDimensionAudit],
    clock: Clock,
) -> ManualDimensionAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return ManualDimensionAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualDimensionAuditWorkflow:
    """Moves manual dimension audits through their life cycle and keeps a journal of what it did."""

    store: ManualDimensionAuditStore
    validator: ManualDimensionAuditValidator
    clock: Clock
    journal: list[str]
    engine: ManualDimensionAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual dimension audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualDimensionAuditStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual dimension audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualDimensionAuditStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual dimension audit {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_dimension_audit_workflow(
    store: ManualDimensionAuditStore,
    clock: Clock,
) -> ManualDimensionAuditWorkflow:
    return ManualDimensionAuditWorkflow(
        store=store,
        validator=default_manual_dimension_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_dimension_audit_engine(),
    )


def merge_manual_dimension_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_dimension_audit_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_manual_dimension_audit_code(code: str) -> str:
    """Puts a manual dimension audit code in its canonical MDA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MDA-"):
        return clean
    return f"MDA-{clean.replace(' ', '-')}"
