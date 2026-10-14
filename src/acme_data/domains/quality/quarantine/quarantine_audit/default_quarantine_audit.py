"""Default quarantine audits: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultQuarantineAuditStatus(StrEnum):
    """Where a default quarantine audit is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultQuarantineAudit:
    """A default quarantine audit. Its code is unique within a tenant."""

    code: str
    title: str
    schema_version: int
    amount: float
    accuracy: float
    category: str
    segment: str
    version: int
    bytes_scanned: int
    feature_name: str
    status: DefaultQuarantineAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultQuarantineAuditStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultQuarantineAuditStatus) -> bool:
        match self.status:
            case DefaultQuarantineAuditStatus.CREATED:
                return next_ == DefaultQuarantineAuditStatus.VALIDATED or next_ == DefaultQuarantineAuditStatus.RETIRED
            case DefaultQuarantineAuditStatus.VALIDATED:
                return next_ == DefaultQuarantineAuditStatus.PUBLISHED or next_ == DefaultQuarantineAuditStatus.RETIRED
            case DefaultQuarantineAuditStatus.PUBLISHED:
                match next_:
                    case DefaultQuarantineAuditStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultQuarantineAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default quarantine audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_total(self) -> float:
        return round(self.accuracy - self.amount, 2)

    def copy(self) -> DefaultQuarantineAudit:
        return DefaultQuarantineAudit(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            amount=self.amount,
            accuracy=self.accuracy,
            category=self.category,
            segment=self.segment,
            version=self.version,
            bytes_scanned=self.bytes_scanned,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_default_quarantine_audit(code: str, title: str) -> DefaultQuarantineAudit:
    """Starts a default quarantine audit in status created."""
    return DefaultQuarantineAudit(
        code=code,
        title=title,
        schema_version=0,
        amount=0.0,
        accuracy=0.0,
        category="",
        segment="",
        version=0,
        bytes_scanned=0,
        feature_name="",
        status=DefaultQuarantineAuditStatus.CREATED,
    )


class DefaultQuarantineAuditRule(Protocol):
    """A rule a default quarantine audit must pass. Check returns its problems, or none."""

    def check(self, item: DefaultQuarantineAudit) -> list[str]: ...


@dataclass
class DefaultQuarantineAuditCategoryLengthRule:
    max_length: int

    def check(self, item: DefaultQuarantineAudit) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultQuarantineAuditCodePrefixRule:
    prefix: str

    def check(self, item: DefaultQuarantineAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultQuarantineAuditRequiredCodeRule:
    message: str

    def check(self, item: DefaultQuarantineAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultQuarantineAuditAmountRangeRule:
    min: float
    max: float

    def check(self, item: DefaultQuarantineAudit) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultQuarantineAuditValidator:
    """Runs every rule of a default quarantine audit."""

    rules: list[DefaultQuarantineAuditRule]

    def validate(self, item: DefaultQuarantineAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultQuarantineAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultQuarantineAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_quarantine_audit_validator() -> DefaultQuarantineAuditValidator:
    return DefaultQuarantineAuditValidator(
        rules=[DefaultQuarantineAuditCategoryLengthRule(max_length=86400), DefaultQuarantineAuditCodePrefixRule(prefix="ACM"), DefaultQuarantineAuditRequiredCodeRule(message="default quarantine audit needs this field"), DefaultQuarantineAuditAmountRangeRule(min=0.0, max=4924.4)],
    )


class DefaultQuarantineAuditStore(Protocol):
    """Keeps default quarantine audits by code."""

    def find(self, code: str) -> DefaultQuarantineAudit | None: ...

    def save(self, item: DefaultQuarantineAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultQuarantineAudit]: ...


@dataclass
class MemoryDefaultQuarantineAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultQuarantineAudit]
    order: list[str]

    def find(self, code: str) -> DefaultQuarantineAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultQuarantineAudit) -> None:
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

    def list(self) -> list[DefaultQuarantineAudit]:
        out: list[DefaultQuarantineAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_quarantine_audit_store() -> DefaultQuarantineAuditStore:
    return MemoryDefaultQuarantineAuditStore(items={}, order=[])


@dataclass
class CachedDefaultQuarantineAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultQuarantineAuditStore
    entries: dict[str, DefaultQuarantineAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultQuarantineAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultQuarantineAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultQuarantineAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultQuarantineAudit]:
        return self.inner.list()


def new_cached_default_quarantine_audit_store(
    inner: MemoryDefaultQuarantineAuditStore,
    ttl: int,
    clock: Clock,
) -> DefaultQuarantineAuditStore:
    return CachedDefaultQuarantineAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultQuarantineAuditQuery:
    """Selects default quarantine audits. Empty fields match all."""

    category: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultQuarantineAudit) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultQuarantineAudit]) -> list[DefaultQuarantineAudit]:
        matched: list[DefaultQuarantineAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_quarantine_audits(
    store: DefaultQuarantineAuditStore,
    query: DefaultQuarantineAuditQuery,
) -> list[DefaultQuarantineAudit]:
    return query.apply(store.list())


class DefaultQuarantineAuditAdjuster(Protocol):
    """One step of the default quarantine audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultQuarantineAudit, value: float) -> float: ...


@dataclass
class RoundingDefaultQuarantineAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultQuarantineAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredDefaultQuarantineAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultQuarantineAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedDefaultQuarantineAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultQuarantineAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultQuarantineAuditAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: DefaultQuarantineAudit, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class MinimumDefaultQuarantineAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultQuarantineAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDefaultQuarantineAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultQuarantineAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultQuarantineAuditEngine:
    """Runs the default quarantine audit steps in order and keeps a trace of each."""

    steps: list[DefaultQuarantineAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultQuarantineAudit) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultQuarantineAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_quarantine_audit_engine(flags: Registry) -> DefaultQuarantineAuditEngine:
    return DefaultQuarantineAuditEngine(
        steps=[RoundingDefaultQuarantineAuditAdjuster(step=0.1), TieredDefaultQuarantineAuditAdjuster(bounds=[6008.0, 6172.0], rates=[0.82, 0.95]), FlaggedDefaultQuarantineAuditAdjuster(flags=flags, flag="default-quarantine-audit-weighted", percent=-1.2), DefaultQuarantineAuditAccuracyOffsetAdjuster(weight=1.45), MinimumDefaultQuarantineAuditAdjuster(minimum=40.9), PercentDefaultQuarantineAuditAdjuster(percent=-10.9)],
        trace=[],
        floor=0.9,
        ceiling=23513.9,
    )


@dataclass
class DefaultQuarantineAuditReport:
    """Totals of default quarantine audits by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_default_quarantine_audit_report(
    title: str,
    items: list[DefaultQuarantineAudit],
    clock: Clock,
) -> DefaultQuarantineAuditReport:
    groups: dict[str, list[DefaultQuarantineAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultQuarantineAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return DefaultQuarantineAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultQuarantineAuditDesk:
    """Moves default quarantine audits through their life cycle and keeps a journal of what it did."""

    store: DefaultQuarantineAuditStore
    validator: DefaultQuarantineAuditValidator
    clock: Clock
    journal: list[str]
    engine: DefaultQuarantineAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default quarantine audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultQuarantineAuditStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default quarantine audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultQuarantineAuditStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default quarantine audit {code} not found")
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


def new_default_quarantine_audit_desk(
    store: DefaultQuarantineAuditStore,
    clock: Clock,
    flags: Registry,
) -> DefaultQuarantineAuditDesk:
    return DefaultQuarantineAuditDesk(
        store=store,
        validator=default_default_quarantine_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_default_quarantine_audit_engine(flags),
    )


def default_quarantine_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_default_quarantine_audit_code(code: str) -> str:
    """Puts a default quarantine audit code in its canonical DQA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DQA-"):
        return clean
    return f"DQA-{clean.replace(' ', '-')}"
