"""Export templates: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExportTemplateStatus(StrEnum):
    """Where a export template is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ExportTemplate:
    """The record of a export template and its current status."""

    code: str
    name: str
    retries: int
    revision: int
    floor_value: float
    cost: float
    pinned: bool
    partition: str
    discount: float
    sequence: int
    status: ExportTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportTemplateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ExportTemplateStatus) -> bool:
        match self.status:
            case ExportTemplateStatus.PLANNED:
                return next_ == ExportTemplateStatus.COMPLETED
            case ExportTemplateStatus.SCHEDULED:
                return next_ == ExportTemplateStatus.IN_PROGRESS or next_ == ExportTemplateStatus.CANCELLED
            case ExportTemplateStatus.IN_PROGRESS:
                return next_ == ExportTemplateStatus.COMPLETED or next_ == ExportTemplateStatus.CANCELLED
            case ExportTemplateStatus.COMPLETED:
                return next_ == ExportTemplateStatus.CANCELLED
        return False

    def move_to(self, next_: ExportTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_value(self) -> float:
        return round(float(self.retries) * float(self.revision), 2)

    def copy(self) -> ExportTemplate:
        return ExportTemplate(
            code=self.code,
            name=self.name,
            retries=self.retries,
            revision=self.revision,
            floor_value=self.floor_value,
            cost=self.cost,
            pinned=self.pinned,
            partition=self.partition,
            discount=self.discount,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_export_template(code: str, name: str) -> ExportTemplate:
    """Starts a export template in status planned."""
    return ExportTemplate(
        code=code,
        name=name,
        retries=0,
        revision=0,
        floor_value=0.0,
        cost=0.0,
        pinned=False,
        partition="",
        discount=0.0,
        sequence=0,
        status=ExportTemplateStatus.PLANNED,
    )


class ExportTemplateRule(Protocol):
    """A rule a export template must pass. Check returns its problems, or none."""

    def check(self, item: ExportTemplate) -> list[str]: ...


@dataclass
class ExportTemplateRequiredCodeRule:
    message: str

    def check(self, item: ExportTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportTemplateCodePrefixRule:
    prefix: str

    def check(self, item: ExportTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExportTemplateRequiredPartitionRule:
    message: str

    def check(self, item: ExportTemplate) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportTemplateRetriesRangeRule:
    min: int
    max: int

    def check(self, item: ExportTemplate) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExportTemplateFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: ExportTemplate) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExportTemplateValidator:
    """Runs every rule of a export template."""

    rules: list[ExportTemplateRule]

    def validate(self, item: ExportTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExportTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_template_validator() -> ExportTemplateValidator:
    return ExportTemplateValidator(
        rules=[ExportTemplateRequiredCodeRule(message="export template needs an entry"), ExportTemplateCodePrefixRule(prefix="Q"), ExportTemplateRequiredPartitionRule(message="export template needs a value"), ExportTemplateRetriesRangeRule(min=64, max=1000), ExportTemplateFloorValueRangeRule(min=4.8, max=4250.6)],
    )


class ExportTemplateStore(Protocol):
    """Keeps export templates by code."""

    def find(self, code: str) -> ExportTemplate | None: ...

    def save(self, item: ExportTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportTemplate]: ...


@dataclass
class MemoryExportTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportTemplate]
    order: list[str]

    def find(self, code: str) -> ExportTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportTemplate) -> None:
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

    def list(self) -> list[ExportTemplate]:
        out: list[ExportTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_template_store() -> ExportTemplateStore:
    return MemoryExportTemplateStore(items={}, order=[])


@dataclass
class CachedExportTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportTemplateStore
    entries: dict[str, ExportTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportTemplate]:
        return self.inner.list()


def new_cached_export_template_store(
    inner: MemoryExportTemplateStore,
    ttl: int,
    clock: Clock,
) -> ExportTemplateStore:
    return CachedExportTemplateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportTemplateQuery:
    """Selects export templates. Empty fields match all."""

    name: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExportTemplate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportTemplate]) -> list[ExportTemplate]:
        matched: list[ExportTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_templates(store: ExportTemplateStore, query: ExportTemplateQuery) -> list[ExportTemplate]:
    return query.apply(store.list())


class ExportTemplateModifier(Protocol):
    """One step of the export template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportTemplate, value: float) -> float: ...


@dataclass
class TieredExportTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExportTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedExportTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExportTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExportTemplateSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: ExportTemplate, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class RoundingExportTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExportTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ExportTemplateEngine:
    """Runs the export template steps in order and keeps a trace of each."""

    steps: list[ExportTemplateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExportTemplate) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[ExportTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_export_template_engine(flags: Registry) -> ExportTemplateEngine:
    return ExportTemplateEngine(
        steps=[TieredExportTemplateAdjuster(bounds=[2839.0, 6606.0, 7230.0], rates=[1.14, 1.11, 0.85]), FlaggedExportTemplateAdjuster(flags=flags, flag="export-template-manual", percent=-1.7), ExportTemplateSequenceOffsetAdjuster(weight=0.72), RoundingExportTemplateAdjuster(step=0.1)],
        trace=[],
        floor=3.8,
        ceiling=40418.0,
    )


@dataclass
class ExportTemplateReport:
    """Totals of export templates by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_export_template_report(title: str, items: list[ExportTemplate], clock: Clock) -> ExportTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return ExportTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExportTemplateDesk:
    """Moves export templates through their life cycle and keeps a journal of what it did."""

    store: ExportTemplateStore
    validator: ExportTemplateValidator
    clock: Clock
    journal: list[str]
    engine: ExportTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export template {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportTemplateStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportTemplateStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export template {code} not found")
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


def new_export_template_desk(store: ExportTemplateStore, clock: Clock, flags: Registry) -> ExportTemplateDesk:
    return ExportTemplateDesk(
        store=store,
        validator=default_export_template_validator(),
        clock=clock,
        journal=[],
        engine=default_export_template_engine(flags),
    )


def export_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def normalize_export_template_code(code: str) -> str:
    """Puts a export template code in its canonical ET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ET-"):
        return clean
    return f"ET-{clean.replace(' ', '-')}"


def probe_export_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("export-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
