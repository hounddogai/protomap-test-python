"""Capped analysis audits: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedAnalysisAuditStatus(StrEnum):
    """Where a capped analysis audit is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedAnalysisAudit:
    """One capped analysis audit, with what the planners need to act on it."""

    code: str
    label: str
    margin: float
    country: str
    dataset_id: str
    expires_at: int
    phone: str
    status: CappedAnalysisAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedAnalysisAuditStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedAnalysisAuditStatus) -> bool:
        match self.status:
            case CappedAnalysisAuditStatus.NEW:
                return next_ == CappedAnalysisAuditStatus.DONE or next_ == CappedAnalysisAuditStatus.FAILED
            case CappedAnalysisAuditStatus.QUEUED:
                return next_ == CappedAnalysisAuditStatus.RUNNING
            case CappedAnalysisAuditStatus.RUNNING:
                return next_ == CappedAnalysisAuditStatus.DONE or next_ == CappedAnalysisAuditStatus.FAILED
            case CappedAnalysisAuditStatus.DONE:
                match next_:
                    case CappedAnalysisAuditStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedAnalysisAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped analysis audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_value(self) -> float:
        return round(self.margin - float(self.expires_at), 2)

    def copy(self) -> CappedAnalysisAudit:
        return CappedAnalysisAudit(
            code=self.code,
            label=self.label,
            margin=self.margin,
            country=self.country,
            dataset_id=self.dataset_id,
            expires_at=self.expires_at,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_capped_analysis_audit(code: str, label: str) -> CappedAnalysisAudit:
    """Starts a capped analysis audit in status new."""
    return CappedAnalysisAudit(
        code=code,
        label=label,
        margin=0.0,
        country="",
        dataset_id="",
        expires_at=0,
        phone="",
        status=CappedAnalysisAuditStatus.NEW,
    )


class CappedAnalysisAuditRule(Protocol):
    """A rule a capped analysis audit must pass. Check returns its problems, or none."""

    def check(self, item: CappedAnalysisAudit) -> list[str]: ...


@dataclass
class CappedAnalysisAuditLabelLengthRule:
    max_length: int

    def check(self, item: CappedAnalysisAudit) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedAnalysisAuditCountryLengthRule:
    max_length: int

    def check(self, item: CappedAnalysisAudit) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedAnalysisAuditAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CappedAnalysisAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class CappedAnalysisAuditRequiredDatasetIdRule:
    message: str

    def check(self, item: CappedAnalysisAudit) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedAnalysisAuditExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedAnalysisAudit) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedAnalysisAuditCodePrefixRule:
    prefix: str

    def check(self, item: CappedAnalysisAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedAnalysisAuditValidator:
    """Runs every rule of a capped analysis audit."""

    rules: list[CappedAnalysisAuditRule]

    def validate(self, item: CappedAnalysisAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedAnalysisAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedAnalysisAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_analysis_audit_validator() -> CappedAnalysisAuditValidator:
    return CappedAnalysisAuditValidator(
        rules=[CappedAnalysisAuditLabelLengthRule(max_length=86400), CappedAnalysisAuditCountryLengthRule(max_length=86400), CappedAnalysisAuditAllowedCodeRule(allowed=["global", "legacy"]), CappedAnalysisAuditRequiredDatasetIdRule(message="capped analysis audit needs an entry"), CappedAnalysisAuditExpiresAtRangeRule(min=64, max=86400), CappedAnalysisAuditCodePrefixRule(prefix="REF")],
    )


class CappedAnalysisAuditStore(Protocol):
    """Keeps capped analysis audits by code."""

    def find(self, code: str) -> CappedAnalysisAudit | None: ...

    def save(self, item: CappedAnalysisAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedAnalysisAudit]: ...


@dataclass
class MemoryCappedAnalysisAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedAnalysisAudit]
    order: list[str]

    def find(self, code: str) -> CappedAnalysisAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedAnalysisAudit) -> None:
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

    def list(self) -> list[CappedAnalysisAudit]:
        out: list[CappedAnalysisAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_analysis_audit_store() -> CappedAnalysisAuditStore:
    return MemoryCappedAnalysisAuditStore(items={}, order=[])


@dataclass
class CachedCappedAnalysisAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedAnalysisAuditStore
    entries: dict[str, CappedAnalysisAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedAnalysisAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedAnalysisAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedAnalysisAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedAnalysisAudit]:
        return self.inner.list()


def new_cached_capped_analysis_audit_store(
    inner: MemoryCappedAnalysisAuditStore,
    ttl: int,
    clock: Clock,
) -> CappedAnalysisAuditStore:
    return CachedCappedAnalysisAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedAnalysisAuditQuery:
    """Selects capped analysis audits. Empty fields match all."""

    country: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedAnalysisAudit) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedAnalysisAudit]) -> list[CappedAnalysisAudit]:
        matched: list[CappedAnalysisAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_analysis_audits(
    store: CappedAnalysisAuditStore,
    query: CappedAnalysisAuditQuery,
) -> list[CappedAnalysisAudit]:
    return query.apply(store.list())


class CappedAnalysisAuditFactor(Protocol):
    """One step of the capped analysis audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedAnalysisAudit, value: float) -> float: ...


@dataclass
class RoundingCappedAnalysisAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedAnalysisAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumCappedAnalysisAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedAnalysisAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedAnalysisAuditExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: CappedAnalysisAudit, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class CappedAnalysisAuditEngine:
    """Runs the capped analysis audit steps in order and keeps a trace of each."""

    steps: list[CappedAnalysisAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedAnalysisAudit) -> float:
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

    def evaluate_all(self, items: list[CappedAnalysisAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_analysis_audit_engine() -> CappedAnalysisAuditEngine:
    return CappedAnalysisAuditEngine(
        steps=[RoundingCappedAnalysisAuditAdjuster(step=5.0), MinimumCappedAnalysisAuditAdjuster(minimum=38.3), CappedAnalysisAuditExpiresAtOffsetAdjuster(weight=1.77)],
        trace=[],
        floor=4.6,
        ceiling=58123.7,
    )


@dataclass
class CappedAnalysisAuditReport:
    """Totals of capped analysis audits by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_capped_analysis_audit_report(
    title: str,
    items: list[CappedAnalysisAudit],
    clock: Clock,
) -> CappedAnalysisAuditReport:
    groups: dict[str, list[CappedAnalysisAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedAnalysisAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return CappedAnalysisAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedAnalysisAuditManager:
    """Moves capped analysis audits through their life cycle and keeps a journal of what it did."""

    store: CappedAnalysisAuditStore
    validator: CappedAnalysisAuditValidator
    clock: Clock
    journal: list[str]
    engine: CappedAnalysisAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped analysis audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedAnalysisAuditStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped analysis audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedAnalysisAuditStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped analysis audit {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_analysis_audit_manager(store: CappedAnalysisAuditStore, clock: Clock) -> CappedAnalysisAuditManager:
    return CappedAnalysisAuditManager(
        store=store,
        validator=default_capped_analysis_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_analysis_audit_engine(),
    )


def merge_capped_analysis_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_analysis_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 32489.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 32489.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_analysis_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_capped_analysis_audit_code(code: str) -> str:
    """Puts a capped analysis audit code in its canonical CAA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CAA-"):
        return clean
    return f"CAA-{clean.replace(' ', '-')}"
