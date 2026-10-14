"""Primary purpose audits: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryPurposeAuditStatus(StrEnum):
    """Where a primary purpose audit is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryPurposeAudit:
    """A primary purpose audit as the purpose team keeps it."""

    code: str
    name: str
    starts_at: int
    checksum: str
    version: int
    discount: float
    floor_value: float
    status: PrimaryPurposeAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryPurposeAuditStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryPurposeAuditStatus) -> bool:
        match self.status:
            case PrimaryPurposeAuditStatus.NEW:
                return next_ == PrimaryPurposeAuditStatus.DONE
            case PrimaryPurposeAuditStatus.QUEUED:
                match next_:
                    case PrimaryPurposeAuditStatus.DONE:
                        return True
                return False
            case PrimaryPurposeAuditStatus.RUNNING:
                match next_:
                    case PrimaryPurposeAuditStatus.FAILED:
                        return True
                return False
            case PrimaryPurposeAuditStatus.DONE:
                return next_ == PrimaryPurposeAuditStatus.FAILED
        return False

    def move_to(self, next_: PrimaryPurposeAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary purpose audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'primary purpose audit'} {self.code}"

    def projected_value(self) -> float:
        return round(self.discount - float(self.version), 2)

    def copy(self) -> PrimaryPurposeAudit:
        return PrimaryPurposeAudit(
            code=self.code,
            name=self.name,
            starts_at=self.starts_at,
            checksum=self.checksum,
            version=self.version,
            discount=self.discount,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_purpose_audit(code: str, name: str) -> PrimaryPurposeAudit:
    """Starts a primary purpose audit in status new."""
    return PrimaryPurposeAudit(
        code=code,
        name=name,
        starts_at=0,
        checksum="",
        version=0,
        discount=0.0,
        floor_value=0.0,
        status=PrimaryPurposeAuditStatus.NEW,
    )


class PrimaryPurposeAuditRule(Protocol):
    """A rule a primary purpose audit must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryPurposeAudit) -> list[str]: ...


@dataclass
class PrimaryPurposeAuditFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryPurposeAudit) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryPurposeAuditCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryPurposeAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryPurposeAuditRequiredChecksumRule:
    message: str

    def check(self, item: PrimaryPurposeAudit) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryPurposeAuditVersionRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryPurposeAudit) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class PrimaryPurposeAuditStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryPurposeAudit) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class PrimaryPurposeAuditValidator:
    """Runs every rule of a primary purpose audit."""

    rules: list[PrimaryPurposeAuditRule]

    def validate(self, item: PrimaryPurposeAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryPurposeAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryPurposeAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_purpose_audit_validator() -> PrimaryPurposeAuditValidator:
    return PrimaryPurposeAuditValidator(
        rules=[PrimaryPurposeAuditFloorValueRangeRule(min=0.1, max=776.4), PrimaryPurposeAuditCodeLengthRule(max_length=80), PrimaryPurposeAuditRequiredChecksumRule(message="primary purpose audit needs a value"), PrimaryPurposeAuditVersionRangeRule(min=120, max=3600), PrimaryPurposeAuditStartsAtRangeRule(min=120, max=86400)],
    )


class PrimaryPurposeAuditStore(Protocol):
    """Keeps primary purpose audits by code."""

    def find(self, code: str) -> PrimaryPurposeAudit | None: ...

    def save(self, item: PrimaryPurposeAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryPurposeAudit]: ...


@dataclass
class MemoryPrimaryPurposeAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryPurposeAudit]
    order: list[str]

    def find(self, code: str) -> PrimaryPurposeAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryPurposeAudit) -> None:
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

    def list(self) -> list[PrimaryPurposeAudit]:
        out: list[PrimaryPurposeAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_purpose_audit_store() -> PrimaryPurposeAuditStore:
    return MemoryPrimaryPurposeAuditStore(items={}, order=[])


@dataclass
class CachedPrimaryPurposeAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryPurposeAuditStore
    entries: dict[str, PrimaryPurposeAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryPurposeAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryPurposeAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryPurposeAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryPurposeAudit]:
        return self.inner.list()


def new_cached_primary_purpose_audit_store(
    inner: MemoryPrimaryPurposeAuditStore,
    ttl: int,
    clock: Clock,
) -> PrimaryPurposeAuditStore:
    return CachedPrimaryPurposeAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryPurposeAuditQuery:
    """Selects primary purpose audits. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryPurposeAudit) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryPurposeAudit]) -> list[PrimaryPurposeAudit]:
        matched: list[PrimaryPurposeAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_purpose_audits(
    store: PrimaryPurposeAuditStore,
    query: PrimaryPurposeAuditQuery,
) -> list[PrimaryPurposeAudit]:
    return query.apply(store.list())


class PrimaryPurposeAuditFactor(Protocol):
    """One step of the primary purpose audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryPurposeAudit, value: float) -> float: ...


@dataclass
class TieredPrimaryPurposeAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryPurposeAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryPurposeAuditVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: PrimaryPurposeAudit, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class MinimumPrimaryPurposeAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryPurposeAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedPrimaryPurposeAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryPurposeAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimaryPurposeAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryPurposeAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentPrimaryPurposeAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryPurposeAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryPurposeAuditEngine:
    """Runs the primary purpose audit steps in order and keeps a trace of each."""

    steps: list[PrimaryPurposeAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryPurposeAudit) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[PrimaryPurposeAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_purpose_audit_engine(flags: Registry) -> PrimaryPurposeAuditEngine:
    return PrimaryPurposeAuditEngine(
        steps=[TieredPrimaryPurposeAuditAdjuster(bounds=[4682.0, 5887.0, 7212.0], rates=[1.01, 1.2, 0.96]), PrimaryPurposeAuditVersionOffsetAdjuster(weight=1.85), MinimumPrimaryPurposeAuditAdjuster(minimum=43.1), FlaggedPrimaryPurposeAuditAdjuster(flags=flags, flag="primary-purpose-audit-pending", percent=-2.1), RoundingPrimaryPurposeAuditAdjuster(step=0.1), PercentPrimaryPurposeAuditAdjuster(percent=7.1)],
        trace=[],
        floor=2.3,
        ceiling=62654.0,
    )


@dataclass
class PrimaryPurposeAuditView:
    """How screens and exports show a primary purpose audit."""

    code: str
    name: str
    starts_at_text: str
    checksum: str
    version: str
    discount: str
    floor_value_text: str
    status_label: str


def to_primary_purpose_audit_view(item: PrimaryPurposeAudit) -> PrimaryPurposeAuditView:
    return PrimaryPurposeAuditView(
        code=item.code,
        name=truncate(item.name, 80),
        starts_at_text=str(item.starts_at),
        checksum=item.checksum,
        version=str(item.version),
        discount=format(item.discount, ".2f"),
        floor_value_text=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_purpose_audit_views(items: list[PrimaryPurposeAudit]) -> list[PrimaryPurposeAuditView]:
    views: list[PrimaryPurposeAuditView] = []
    for item in items:
        views.append(to_primary_purpose_audit_view(item))
    return views


def sum_primary_purpose_audit_view(view: PrimaryPurposeAuditView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_version = int(view.version)
    parsed_discount = float(view.discount)
    return float(parsed_starts_at) + float(parsed_version) + parsed_discount


@dataclass
class PrimaryPurposeAuditReport:
    """Totals of primary purpose audits by name."""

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


def build_primary_purpose_audit_report(
    title: str,
    items: list[PrimaryPurposeAudit],
    clock: Clock,
) -> PrimaryPurposeAuditReport:
    groups: dict[str, list[PrimaryPurposeAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryPurposeAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return PrimaryPurposeAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryPurposeAuditCoordinator:
    """Moves primary purpose audits through their life cycle and keeps a journal of what it did."""

    store: PrimaryPurposeAuditStore
    validator: PrimaryPurposeAuditValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryPurposeAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary purpose audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryPurposeAuditStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary purpose audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryPurposeAuditStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary purpose audit {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_purpose_audit_coordinator(
    store: PrimaryPurposeAuditStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryPurposeAuditCoordinator:
    return PrimaryPurposeAuditCoordinator(
        store=store,
        validator=default_primary_purpose_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_purpose_audit_engine(flags),
    )


def primary_purpose_audit_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def primary_purpose_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98831.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98831.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_primary_purpose_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-purpose-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
