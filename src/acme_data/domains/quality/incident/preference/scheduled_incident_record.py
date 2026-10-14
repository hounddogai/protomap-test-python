"""Scheduled incident records: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.run_template.manual_check_run_template import ManualCheckRunTemplate
from acme_data.domains.quality.check_run.run_template.scheduled_check_run_metric import (
    classify_scheduled_check_run_metric,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledIncidentRecordStatus(StrEnum):
    """Where a scheduled incident record is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledIncidentRecord:
    """A scheduled incident record as the incident team keeps it."""

    code: str
    label: str
    external_ref: str
    score: float
    budget: float
    checksum: str
    weight: float
    phone: str
    priority: int
    dataset_id: str
    channel: str
    status: ScheduledIncidentRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledIncidentRecordStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledIncidentRecordStatus) -> bool:
        match self.status:
            case ScheduledIncidentRecordStatus.PROPOSED:
                match next_:
                    case ScheduledIncidentRecordStatus.WITHDRAWN:
                        return True
                return False
            case ScheduledIncidentRecordStatus.APPROVED:
                return next_ == ScheduledIncidentRecordStatus.REJECTED or next_ == ScheduledIncidentRecordStatus.WITHDRAWN
            case ScheduledIncidentRecordStatus.REJECTED:
                match next_:
                    case ScheduledIncidentRecordStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledIncidentRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled incident record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'scheduled incident record'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.budget * self.score, 2)

    def copy(self) -> ScheduledIncidentRecord:
        return ScheduledIncidentRecord(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            score=self.score,
            budget=self.budget,
            checksum=self.checksum,
            weight=self.weight,
            phone=self.phone,
            priority=self.priority,
            dataset_id=self.dataset_id,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_scheduled_incident_record(code: str, label: str) -> ScheduledIncidentRecord:
    """Starts a scheduled incident record in status proposed."""
    return ScheduledIncidentRecord(
        code=code,
        label=label,
        external_ref="",
        score=0.0,
        budget=0.0,
        checksum="",
        weight=0.0,
        phone="",
        priority=0,
        dataset_id="",
        channel="",
        status=ScheduledIncidentRecordStatus.PROPOSED,
    )


class ScheduledIncidentRecordRule(Protocol):
    """A rule a scheduled incident record must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledIncidentRecord) -> list[str]: ...


@dataclass
class ScheduledIncidentRecordRequiredChecksumRule:
    message: str

    def check(self, item: ScheduledIncidentRecord) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledIncidentRecordCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledIncidentRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledIncidentRecordScoreRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledIncidentRecord) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class ScheduledIncidentRecordLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledIncidentRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledIncidentRecordExternalRefLengthRule:
    max_length: int

    def check(self, item: ScheduledIncidentRecord) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledIncidentRecordCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledIncidentRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledIncidentRecordValidator:
    """Runs every rule of a scheduled incident record."""

    rules: list[ScheduledIncidentRecordRule]

    def validate(self, item: ScheduledIncidentRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledIncidentRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledIncidentRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_incident_record_validator() -> ScheduledIncidentRecordValidator:
    return ScheduledIncidentRecordValidator(
        rules=[ScheduledIncidentRecordRequiredChecksumRule(message="scheduled incident record needs a value"), ScheduledIncidentRecordCodePrefixRule(prefix="OPS"), ScheduledIncidentRecordScoreRangeRule(min=7.6, max=3413.4), ScheduledIncidentRecordLabelLengthRule(max_length=16), ScheduledIncidentRecordExternalRefLengthRule(max_length=3600), ScheduledIncidentRecordCodeLengthRule(max_length=16)],
    )


class ScheduledIncidentRecordStore(Protocol):
    """Keeps scheduled incident records by code."""

    def find(self, code: str) -> ScheduledIncidentRecord | None: ...

    def save(self, item: ScheduledIncidentRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledIncidentRecord]: ...


@dataclass
class MemoryScheduledIncidentRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledIncidentRecord]
    order: list[str]

    def find(self, code: str) -> ScheduledIncidentRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledIncidentRecord) -> None:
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

    def list(self) -> list[ScheduledIncidentRecord]:
        out: list[ScheduledIncidentRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_incident_record_store() -> ScheduledIncidentRecordStore:
    return MemoryScheduledIncidentRecordStore(items={}, order=[])


@dataclass
class CachedScheduledIncidentRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledIncidentRecordStore
    entries: dict[str, ScheduledIncidentRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledIncidentRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledIncidentRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledIncidentRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledIncidentRecord]:
        return self.inner.list()


def new_cached_scheduled_incident_record_store(
    inner: MemoryScheduledIncidentRecordStore,
    ttl: int,
    clock: Clock,
) -> ScheduledIncidentRecordStore:
    return CachedScheduledIncidentRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledIncidentRecordQuery:
    """Selects scheduled incident records. Empty fields match all."""

    channel: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledIncidentRecord) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledIncidentRecord]) -> list[ScheduledIncidentRecord]:
        matched: list[ScheduledIncidentRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_incident_records(
    store: ScheduledIncidentRecordStore,
    query: ScheduledIncidentRecordQuery,
) -> list[ScheduledIncidentRecord]:
    return query.apply(store.list())


class ScheduledIncidentRecordModifier(Protocol):
    """One step of the scheduled incident record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledIncidentRecord, value: float) -> float: ...


@dataclass
class CapScheduledIncidentRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledIncidentRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredScheduledIncidentRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledIncidentRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingScheduledIncidentRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledIncidentRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumScheduledIncidentRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledIncidentRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledIncidentRecordEngine:
    """Runs the scheduled incident record steps in order and keeps a trace of each."""

    steps: list[ScheduledIncidentRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledIncidentRecord) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[ScheduledIncidentRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_incident_record_engine() -> ScheduledIncidentRecordEngine:
    return ScheduledIncidentRecordEngine(
        steps=[CapScheduledIncidentRecordAdjuster(cap=26028.0), TieredScheduledIncidentRecordAdjuster(bounds=[428.0, 2005.0, 5410.0], rates=[1.03, 1.07, 1.16]), RoundingScheduledIncidentRecordAdjuster(step=0.1), MinimumScheduledIncidentRecordAdjuster(minimum=7.1)],
        trace=[],
        floor=4.1,
        ceiling=1696.4,
    )


@dataclass
class ScheduledIncidentRecordReport:
    """Totals of scheduled incident records by channel."""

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


def build_scheduled_incident_record_report(
    title: str,
    items: list[ScheduledIncidentRecord],
    clock: Clock,
) -> ScheduledIncidentRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledIncidentRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledIncidentRecordManager:
    """Moves scheduled incident records through their life cycle and keeps a journal of what it did."""

    store: ScheduledIncidentRecordStore
    validator: ScheduledIncidentRecordValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledIncidentRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled incident record {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledIncidentRecordStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled incident record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledIncidentRecordStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled incident record {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_scheduled_incident_record_manager(
    store: ScheduledIncidentRecordStore,
    clock: Clock,
) -> ScheduledIncidentRecordManager:
    return ScheduledIncidentRecordManager(
        store=store,
        validator=default_scheduled_incident_record_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_incident_record_engine(),
    )


def classify_scheduled_incident_record(score: float) -> str:
    """Names the band a scheduled incident record score falls in."""
    if score < 30.1:
        return "elevated"
    if score < 49.6:
        return "minimal"
    if score < 63.1:
        return "critical"
    return "high"


def merge_scheduled_incident_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_scheduled_incident_record_code(code: str) -> str:
    """Puts a scheduled incident record code in its canonical SIR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SIR-"):
        return clean
    return f"SIR-{clean.replace(' ', '-')}"


def summarize_manual_check_run_templates_for_record(items: list[ManualCheckRunTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_scheduled_incident_records_from_template(
    items: list[ManualCheckRunTemplate],
) -> list[ScheduledIncidentRecord]:
    out: list[ScheduledIncidentRecord] = []
    for item in items:
        derived = new_scheduled_incident_record(item.code + "-draft", item.label())
        out.append(derived)
    return out


def allocate_scheduled_incident_record(item: ScheduledIncidentRecord) -> str:
    return classify_scheduled_check_run_metric(item.adjusted_exposure())
