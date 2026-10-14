"""Export quotas: the record, its validation rules, stores, calculation, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExportQuotaStatus(StrEnum):
    """Where a export quota is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ExportQuota:
    """A export quota. Its code is unique within a tenant."""

    code: str
    title: str
    pinned: bool
    segment: str
    feature_name: str
    archived: bool
    priority: int
    batch_size: int
    status: ExportQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportQuotaStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ExportQuotaStatus) -> bool:
        match self.status:
            case ExportQuotaStatus.DRAFT:
                match next_:
                    case ExportQuotaStatus.PENDING:
                        return True
                return False
            case ExportQuotaStatus.PENDING:
                match next_:
                    case ExportQuotaStatus.CLOSED:
                        return True
                return False
            case ExportQuotaStatus.ACTIVE:
                return next_ == ExportQuotaStatus.SUSPENDED or next_ == ExportQuotaStatus.CLOSED
            case ExportQuotaStatus.SUSPENDED:
                match next_:
                    case ExportQuotaStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ExportQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_total(self) -> float:
        return round(float(self.priority) - float(self.batch_size), 2)

    def copy(self) -> ExportQuota:
        return ExportQuota(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            segment=self.segment,
            feature_name=self.feature_name,
            archived=self.archived,
            priority=self.priority,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_export_quota(code: str, title: str) -> ExportQuota:
    """Starts a export quota in status draft."""
    return ExportQuota(
        code=code,
        title=title,
        pinned=False,
        segment="",
        feature_name="",
        archived=False,
        priority=0,
        batch_size=0,
        status=ExportQuotaStatus.DRAFT,
    )


class ExportQuotaRule(Protocol):
    """A rule a export quota must pass. Check returns its problems, or none."""

    def check(self, item: ExportQuota) -> list[str]: ...


@dataclass
class ExportQuotaPriorityRangeRule:
    min: int
    max: int

    def check(self, item: ExportQuota) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExportQuotaCodeLengthRule:
    max_length: int

    def check(self, item: ExportQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportQuotaTitleLengthRule:
    max_length: int

    def check(self, item: ExportQuota) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportQuotaValidator:
    """Runs every rule of a export quota."""

    rules: list[ExportQuotaRule]

    def validate(self, item: ExportQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExportQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_quota_validator() -> ExportQuotaValidator:
    return ExportQuotaValidator(
        rules=[ExportQuotaPriorityRangeRule(min=16, max=16), ExportQuotaCodeLengthRule(max_length=1000), ExportQuotaTitleLengthRule(max_length=255)],
    )


class ExportQuotaStore(Protocol):
    """Keeps export quotas by code."""

    def find(self, code: str) -> ExportQuota | None: ...

    def save(self, item: ExportQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportQuota]: ...


@dataclass
class MemoryExportQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportQuota]
    order: list[str]

    def find(self, code: str) -> ExportQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportQuota) -> None:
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

    def list(self) -> list[ExportQuota]:
        out: list[ExportQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_quota_store() -> ExportQuotaStore:
    return MemoryExportQuotaStore(items={}, order=[])


@dataclass
class CachedExportQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportQuotaStore
    entries: dict[str, ExportQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportQuota]:
        return self.inner.list()


def new_cached_export_quota_store(inner: MemoryExportQuotaStore, ttl: int, clock: Clock) -> ExportQuotaStore:
    return CachedExportQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportQuotaQuery:
    """Selects export quotas. Empty fields match all."""

    segment: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExportQuota) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportQuota]) -> list[ExportQuota]:
        matched: list[ExportQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_quotas(store: ExportQuotaStore, query: ExportQuotaQuery) -> list[ExportQuota]:
    return query.apply(store.list())


class ExportQuotaStep(Protocol):
    """One step of the export quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportQuota, value: float) -> float: ...


@dataclass
class ExportQuotaPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: ExportQuota, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class RoundingExportQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExportQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredExportQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExportQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapExportQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExportQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedExportQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExportQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentExportQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExportQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExportQuotaEngine:
    """Runs the export quota steps in order and keeps a trace of each."""

    steps: list[ExportQuotaStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExportQuota) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExportQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_export_quota_engine(flags: Registry) -> ExportQuotaEngine:
    return ExportQuotaEngine(
        steps=[ExportQuotaPriorityOffsetAdjuster(weight=1.45), RoundingExportQuotaAdjuster(step=5.0), TieredExportQuotaAdjuster(bounds=[5463.0, 5918.0], rates=[1.02, 0.95]), CapExportQuotaAdjuster(cap=31179.0), FlaggedExportQuotaAdjuster(flags=flags, flag="export-quota-capped", percent=5.6), PercentExportQuotaAdjuster(percent=20.4)],
        trace=[],
        floor=3.1,
        ceiling=9507.9,
    )


@dataclass
class ExportQuotaView:
    """How screens and exports show a export quota."""

    code: str
    title: str
    pinned: str
    segment: str
    feature_name: str
    archived: str
    priority: str
    batch_size: str
    status_label: str


def to_export_quota_view(item: ExportQuota) -> ExportQuotaView:
    return ExportQuotaView(
        code=truncate(item.code, 120),
        title=item.title,
        pinned=f"{item.pinned}",
        segment=item.segment,
        feature_name=item.feature_name,
        archived=f"{item.archived}",
        priority=str(item.priority),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_export_quota_views(items: list[ExportQuota]) -> list[ExportQuotaView]:
    views: list[ExportQuotaView] = []
    for item in items:
        views.append(to_export_quota_view(item))
    return views


def sum_export_quota_view(view: ExportQuotaView) -> float:
    parsed_priority = int(view.priority)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_priority) + float(parsed_batch_size)


@dataclass
class ExportQuotaReport:
    """Totals of export quotas by segment."""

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


def build_export_quota_report(title: str, items: list[ExportQuota], clock: Clock) -> ExportQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return ExportQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExportQuotaWorkflow:
    """Moves export quotas through their life cycle and keeps a journal of what it did."""

    store: ExportQuotaStore
    validator: ExportQuotaValidator
    clock: Clock
    journal: list[str]
    engine: ExportQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportQuotaStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportQuotaStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export quota {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_export_quota_workflow(store: ExportQuotaStore, clock: Clock, flags: Registry) -> ExportQuotaWorkflow:
    return ExportQuotaWorkflow(
        store=store,
        validator=default_export_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_export_quota_engine(flags),
    )


def export_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11591.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11591.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_export_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("export-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
