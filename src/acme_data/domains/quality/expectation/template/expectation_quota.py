"""Expectation quotas: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExpectationQuotaStatus(StrEnum):
    """Where a expectation quota is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ExpectationQuota:
    """A expectation quota as the expectation team keeps it."""

    code: str
    label: str
    notes: str
    locale: str
    phone: str
    partition: str
    revision: int
    owner_id: str
    status: ExpectationQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationQuotaStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ExpectationQuotaStatus) -> bool:
        match self.status:
            case ExpectationQuotaStatus.PLANNED:
                match next_:
                    case ExpectationQuotaStatus.SCHEDULED:
                        return True
                return False
            case ExpectationQuotaStatus.SCHEDULED:
                match next_:
                    case ExpectationQuotaStatus.IN_PROGRESS | ExpectationQuotaStatus.CANCELLED:
                        return True
                return False
            case ExpectationQuotaStatus.IN_PROGRESS:
                match next_:
                    case ExpectationQuotaStatus.COMPLETED:
                        return True
                return False
            case ExpectationQuotaStatus.COMPLETED:
                return next_ == ExpectationQuotaStatus.CANCELLED
        return False

    def move_to(self, next_: ExpectationQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'expectation quota'} {self.code}"

    def measured_value(self) -> float:
        return float(self.revision)

    def copy(self) -> ExpectationQuota:
        return ExpectationQuota(
            code=self.code,
            label=self.label,
            notes=self.notes,
            locale=self.locale,
            phone=self.phone,
            partition=self.partition,
            revision=self.revision,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_expectation_quota(code: str, label: str) -> ExpectationQuota:
    """Starts a expectation quota in status planned."""
    return ExpectationQuota(
        code=code,
        label=label,
        notes="",
        locale="",
        phone="",
        partition="",
        revision=0,
        owner_id="",
        status=ExpectationQuotaStatus.PLANNED,
    )


class ExpectationQuotaRule(Protocol):
    """A rule a expectation quota must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationQuota) -> list[str]: ...


@dataclass
class ExpectationQuotaNotesLengthRule:
    max_length: int

    def check(self, item: ExpectationQuota) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationQuotaRequiredCodeRule:
    message: str

    def check(self, item: ExpectationQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationQuotaRequiredLocaleRule:
    message: str

    def check(self, item: ExpectationQuota) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationQuotaRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ExpectationQuota) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExpectationQuotaValidator:
    """Runs every rule of a expectation quota."""

    rules: list[ExpectationQuotaRule]

    def validate(self, item: ExpectationQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExpectationQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_quota_validator() -> ExpectationQuotaValidator:
    return ExpectationQuotaValidator(
        rules=[ExpectationQuotaNotesLengthRule(max_length=32), ExpectationQuotaRequiredCodeRule(message="expectation quota needs an entry"), ExpectationQuotaRequiredLocaleRule(message="expectation quota needs a value"), ExpectationQuotaRevisionRangeRule(min=16, max=120)],
    )


class ExpectationQuotaStore(Protocol):
    """Keeps expectation quotas by code."""

    def find(self, code: str) -> ExpectationQuota | None: ...

    def save(self, item: ExpectationQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationQuota]: ...


@dataclass
class MemoryExpectationQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationQuota]
    order: list[str]

    def find(self, code: str) -> ExpectationQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationQuota) -> None:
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

    def list(self) -> list[ExpectationQuota]:
        out: list[ExpectationQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_quota_store() -> ExpectationQuotaStore:
    return MemoryExpectationQuotaStore(items={}, order=[])


@dataclass
class CachedExpectationQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationQuotaStore
    entries: dict[str, ExpectationQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationQuota]:
        return self.inner.list()


def new_cached_expectation_quota_store(
    inner: MemoryExpectationQuotaStore,
    ttl: int,
    clock: Clock,
) -> ExpectationQuotaStore:
    return CachedExpectationQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExpectationQuotaQuery:
    """Selects expectation quotas. Empty fields match all."""

    locale: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationQuota) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationQuota]) -> list[ExpectationQuota]:
        matched: list[ExpectationQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_quotas(store: ExpectationQuotaStore, query: ExpectationQuotaQuery) -> list[ExpectationQuota]:
    return query.apply(store.list())


class ExpectationQuotaFactor(Protocol):
    """One step of the expectation quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationQuota, value: float) -> float: ...


@dataclass
class LocaleExpectationQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ExpectationQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumExpectationQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExpectationQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ExpectationQuotaRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: ExpectationQuota, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class ExpectationQuotaEngine:
    """Runs the expectation quota steps in order and keeps a trace of each."""

    steps: list[ExpectationQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExpectationQuota) -> float:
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

    def evaluate_all(self, items: list[ExpectationQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_expectation_quota_engine() -> ExpectationQuotaEngine:
    return ExpectationQuotaEngine(
        steps=[LocaleExpectationQuotaAdjuster(factors={"central": 1.07, "east": 0.94}), MinimumExpectationQuotaAdjuster(minimum=50.0), ExpectationQuotaRevisionOffsetAdjuster(weight=0.18)],
        trace=[],
        floor=4.7,
        ceiling=50084.0,
    )


@dataclass
class ExpectationQuotaReport:
    """Totals of expectation quotas by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_expectation_quota_report(
    title: str,
    items: list[ExpectationQuota],
    clock: Clock,
) -> ExpectationQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ExpectationQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExpectationQuotaManager:
    """Moves expectation quotas through their life cycle and keeps a journal of what it did."""

    store: ExpectationQuotaStore
    validator: ExpectationQuotaValidator
    clock: Clock
    journal: list[str]
    engine: ExpectationQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExpectationQuotaStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExpectationQuotaStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation quota {code} not found")
        result = self.engine.evaluate(item)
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


def new_expectation_quota_manager(store: ExpectationQuotaStore, clock: Clock) -> ExpectationQuotaManager:
    return ExpectationQuotaManager(
        store=store,
        validator=default_expectation_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_expectation_quota_engine(),
    )


def normalize_expectation_quota_code(code: str) -> str:
    """Puts a expectation quota code in its canonical EQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EQ-"):
        return clean
    return f"EQ-{clean.replace(' ', '-')}"


def expectation_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.88
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_expectation_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("expectation-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
