"""Export snapshots: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExportSnapshotStatus(StrEnum):
    """Where a export snapshot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExportSnapshot:
    """A export snapshot. Its code is unique within a tenant."""

    code: str
    label: str
    watermark: int
    title: str
    checksum: str
    status: ExportSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportSnapshotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExportSnapshotStatus) -> bool:
        match self.status:
            case ExportSnapshotStatus.PROPOSED:
                match next_:
                    case ExportSnapshotStatus.REJECTED | ExportSnapshotStatus.WITHDRAWN:
                        return True
                return False
            case ExportSnapshotStatus.APPROVED:
                return next_ == ExportSnapshotStatus.REJECTED or next_ == ExportSnapshotStatus.WITHDRAWN
            case ExportSnapshotStatus.REJECTED:
                return next_ == ExportSnapshotStatus.WITHDRAWN
        return False

    def move_to(self, next_: ExportSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return float(self.watermark)

    def copy(self) -> ExportSnapshot:
        return ExportSnapshot(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            title=self.title,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_export_snapshot(code: str, label: str) -> ExportSnapshot:
    """Starts a export snapshot in status proposed."""
    return ExportSnapshot(
        code=code,
        label=label,
        watermark=0,
        title="",
        checksum="",
        status=ExportSnapshotStatus.PROPOSED,
    )


class ExportSnapshotRule(Protocol):
    """A rule a export snapshot must pass. Check returns its problems, or none."""

    def check(self, item: ExportSnapshot) -> list[str]: ...


@dataclass
class ExportSnapshotLabelLengthRule:
    max_length: int

    def check(self, item: ExportSnapshot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportSnapshotWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: ExportSnapshot) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExportSnapshotRequiredChecksumRule:
    message: str

    def check(self, item: ExportSnapshot) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: ExportSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExportSnapshotTitleLengthRule:
    max_length: int

    def check(self, item: ExportSnapshot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportSnapshotChecksumLengthRule:
    max_length: int

    def check(self, item: ExportSnapshot) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportSnapshotValidator:
    """Runs every rule of a export snapshot."""

    rules: list[ExportSnapshotRule]

    def validate(self, item: ExportSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExportSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_snapshot_validator() -> ExportSnapshotValidator:
    return ExportSnapshotValidator(
        rules=[ExportSnapshotLabelLengthRule(max_length=86400), ExportSnapshotWatermarkRangeRule(min=32, max=255), ExportSnapshotRequiredChecksumRule(message="export snapshot needs a value"), ExportSnapshotCodePrefixRule(prefix="X"), ExportSnapshotTitleLengthRule(max_length=120), ExportSnapshotChecksumLengthRule(max_length=80)],
    )


class ExportSnapshotStore(Protocol):
    """Keeps export snapshots by code."""

    def find(self, code: str) -> ExportSnapshot | None: ...

    def save(self, item: ExportSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportSnapshot]: ...


@dataclass
class MemoryExportSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportSnapshot]
    order: list[str]

    def find(self, code: str) -> ExportSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportSnapshot) -> None:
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

    def list(self) -> list[ExportSnapshot]:
        out: list[ExportSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_snapshot_store() -> ExportSnapshotStore:
    return MemoryExportSnapshotStore(items={}, order=[])


@dataclass
class CachedExportSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportSnapshotStore
    entries: dict[str, ExportSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportSnapshot]:
        return self.inner.list()


def new_cached_export_snapshot_store(
    inner: MemoryExportSnapshotStore,
    ttl: int,
    clock: Clock,
) -> ExportSnapshotStore:
    return CachedExportSnapshotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportSnapshotQuery:
    """Selects export snapshots. Empty fields match all."""

    label: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExportSnapshot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportSnapshot]) -> list[ExportSnapshot]:
        matched: list[ExportSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_snapshots(store: ExportSnapshotStore, query: ExportSnapshotQuery) -> list[ExportSnapshot]:
    return query.apply(store.list())


class ExportSnapshotModifier(Protocol):
    """One step of the export snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportSnapshot, value: float) -> float: ...


@dataclass
class CapExportSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExportSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentExportSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExportSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedExportSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExportSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExportSnapshotWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: ExportSnapshot, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class LabelExportSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ExportSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ExportSnapshotEngine:
    """Runs the export snapshot steps in order and keeps a trace of each."""

    steps: list[ExportSnapshotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExportSnapshot) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ExportSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_export_snapshot_engine(flags: Registry) -> ExportSnapshotEngine:
    return ExportSnapshotEngine(
        steps=[CapExportSnapshotAdjuster(cap=48897.0), PercentExportSnapshotAdjuster(percent=-5.6), FlaggedExportSnapshotAdjuster(flags=flags, flag="export-snapshot-lenient", percent=4.9), ExportSnapshotWatermarkOffsetAdjuster(weight=0.97), LabelExportSnapshotAdjuster(factors={"retail": 1.12, "north": 0.83})],
        trace=[],
        floor=0.2,
        ceiling=82581.0,
    )


@dataclass
class ExportSnapshotReport:
    """Totals of export snapshots by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_export_snapshot_report(title: str, items: list[ExportSnapshot], clock: Clock) -> ExportSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ExportSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExportSnapshotWorkflow:
    """Moves export snapshots through their life cycle and keeps a journal of what it did."""

    store: ExportSnapshotStore
    validator: ExportSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: ExportSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportSnapshotStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportSnapshotStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export snapshot {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_export_snapshot_workflow(
    store: ExportSnapshotStore,
    clock: Clock,
    flags: Registry,
) -> ExportSnapshotWorkflow:
    return ExportSnapshotWorkflow(
        store=store,
        validator=default_export_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_export_snapshot_engine(flags),
    )


def export_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77989.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77989.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_export_snapshot(score: float) -> str:
    """Names the band a export snapshot score falls in."""
    if score < 61.1:
        return "watch"
    if score < 67.3:
        return "critical"
    if score < 84.9:
        return "minimal"
    return "elevated"


def merge_export_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
