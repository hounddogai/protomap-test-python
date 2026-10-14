"""Global consent records: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalConsentRecordStatus(StrEnum):
    """Where a global consent record is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalConsentRecord:
    """One global consent record, with what the planners need to act on it."""

    code: str
    label: str
    version: int
    title: str
    discount: float
    job_id: str
    status: GlobalConsentRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalConsentRecordStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalConsentRecordStatus) -> bool:
        match self.status:
            case GlobalConsentRecordStatus.CREATED:
                return next_ == GlobalConsentRecordStatus.VALIDATED
            case GlobalConsentRecordStatus.VALIDATED:
                return next_ == GlobalConsentRecordStatus.PUBLISHED or next_ == GlobalConsentRecordStatus.RETIRED
            case GlobalConsentRecordStatus.PUBLISHED:
                return next_ == GlobalConsentRecordStatus.RETIRED
        return False

    def move_to(self, next_: GlobalConsentRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global consent record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_value(self) -> float:
        return round(self.discount - float(self.version), 2)

    def copy(self) -> GlobalConsentRecord:
        return GlobalConsentRecord(
            code=self.code,
            label=self.label,
            version=self.version,
            title=self.title,
            discount=self.discount,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_consent_record(code: str, label: str) -> GlobalConsentRecord:
    """Starts a global consent record in status created."""
    return GlobalConsentRecord(
        code=code,
        label=label,
        version=0,
        title="",
        discount=0.0,
        job_id="",
        status=GlobalConsentRecordStatus.CREATED,
    )


class GlobalConsentRecordRule(Protocol):
    """A rule a global consent record must pass. Check returns its problems, or none."""

    def check(self, item: GlobalConsentRecord) -> list[str]: ...


@dataclass
class GlobalConsentRecordDiscountRangeRule:
    min: float
    max: float

    def check(self, item: GlobalConsentRecord) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalConsentRecordRequiredTitleRule:
    message: str

    def check(self, item: GlobalConsentRecord) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalConsentRecordRequiredLabelRule:
    message: str

    def check(self, item: GlobalConsentRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalConsentRecordValidator:
    """Runs every rule of a global consent record."""

    rules: list[GlobalConsentRecordRule]

    def validate(self, item: GlobalConsentRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalConsentRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalConsentRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_consent_record_validator() -> GlobalConsentRecordValidator:
    return GlobalConsentRecordValidator(
        rules=[GlobalConsentRecordDiscountRangeRule(min=5.9, max=772.2), GlobalConsentRecordRequiredTitleRule(message="global consent record needs this field"), GlobalConsentRecordRequiredLabelRule(message="global consent record needs this field")],
    )


class GlobalConsentRecordStore(Protocol):
    """Keeps global consent records by code."""

    def find(self, code: str) -> GlobalConsentRecord | None: ...

    def save(self, item: GlobalConsentRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalConsentRecord]: ...


@dataclass
class MemoryGlobalConsentRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalConsentRecord]
    order: list[str]

    def find(self, code: str) -> GlobalConsentRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalConsentRecord) -> None:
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

    def list(self) -> list[GlobalConsentRecord]:
        out: list[GlobalConsentRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_consent_record_store() -> GlobalConsentRecordStore:
    return MemoryGlobalConsentRecordStore(items={}, order=[])


@dataclass
class CachedGlobalConsentRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalConsentRecordStore
    entries: dict[str, GlobalConsentRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalConsentRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalConsentRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalConsentRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalConsentRecord]:
        return self.inner.list()


def new_cached_global_consent_record_store(
    inner: MemoryGlobalConsentRecordStore,
    ttl: int,
    clock: Clock,
) -> GlobalConsentRecordStore:
    return CachedGlobalConsentRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalConsentRecordQuery:
    """Selects global consent records. Empty fields match all."""

    label: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalConsentRecord) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalConsentRecord]) -> list[GlobalConsentRecord]:
        matched: list[GlobalConsentRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_consent_records(
    store: GlobalConsentRecordStore,
    query: GlobalConsentRecordQuery,
) -> list[GlobalConsentRecord]:
    return query.apply(store.list())


class GlobalConsentRecordModifier(Protocol):
    """One step of the global consent record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalConsentRecord, value: float) -> float: ...


@dataclass
class PercentGlobalConsentRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalConsentRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlobalConsentRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalConsentRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedGlobalConsentRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalConsentRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGlobalConsentRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalConsentRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalConsentRecordEngine:
    """Runs the global consent record steps in order and keeps a trace of each."""

    steps: list[GlobalConsentRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalConsentRecord) -> float:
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

    def evaluate_all(self, items: list[GlobalConsentRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_consent_record_engine(flags: Registry) -> GlobalConsentRecordEngine:
    return GlobalConsentRecordEngine(
        steps=[PercentGlobalConsentRecordAdjuster(percent=-8.9), MinimumGlobalConsentRecordAdjuster(minimum=16.3), FlaggedGlobalConsentRecordAdjuster(flags=flags, flag="global-consent-record-legacy", percent=2.2), TieredGlobalConsentRecordAdjuster(bounds=[720.0, 7570.0], rates=[1.18, 1.1])],
        trace=[],
        floor=4.8,
        ceiling=39788.8,
    )


@dataclass
class GlobalConsentRecordView:
    """How screens and exports show a global consent record."""

    code: str
    label: str
    version: str
    title_text: str
    discount: str
    job_id: str
    status_label: str


def to_global_consent_record_view(item: GlobalConsentRecord) -> GlobalConsentRecordView:
    return GlobalConsentRecordView(
        code=item.code,
        label=truncate(item.label, 80),
        version=str(item.version),
        title_text=truncate(item.title, 40),
        discount=format(item.discount, ".2f"),
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_global_consent_record_views(items: list[GlobalConsentRecord]) -> list[GlobalConsentRecordView]:
    views: list[GlobalConsentRecordView] = []
    for item in items:
        views.append(to_global_consent_record_view(item))
    return views


def sum_global_consent_record_view(view: GlobalConsentRecordView) -> float:
    parsed_version = int(view.version)
    parsed_discount = float(view.discount)
    return float(parsed_version) + parsed_discount


@dataclass
class GlobalConsentRecordReport:
    """Totals of global consent records by label."""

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


def build_global_consent_record_report(
    title: str,
    items: list[GlobalConsentRecord],
    clock: Clock,
) -> GlobalConsentRecordReport:
    groups: dict[str, list[GlobalConsentRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalConsentRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return GlobalConsentRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalConsentRecordDesk:
    """Moves global consent records through their life cycle and keeps a journal of what it did."""

    store: GlobalConsentRecordStore
    validator: GlobalConsentRecordValidator
    clock: Clock
    journal: list[str]
    engine: GlobalConsentRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global consent record {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalConsentRecordStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global consent record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalConsentRecordStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global consent record {code} not found")
        result = self.engine.compute(item)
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


def new_global_consent_record_desk(
    store: GlobalConsentRecordStore,
    clock: Clock,
    flags: Registry,
) -> GlobalConsentRecordDesk:
    return GlobalConsentRecordDesk(
        store=store,
        validator=default_global_consent_record_validator(),
        clock=clock,
        journal=[],
        engine=default_global_consent_record_engine(flags),
    )


def classify_global_consent_record(score: float) -> str:
    """Names the band a global consent record score falls in."""
    if score < 18.9:
        return "minimal"
    if score < 92.3:
        return "watch"
    if score < 94.6:
        return "ok"
    return "elevated"


def global_consent_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
