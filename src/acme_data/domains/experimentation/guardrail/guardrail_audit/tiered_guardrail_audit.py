"""Tiered guardrail audits: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredGuardrailAuditStatus(StrEnum):
    """Where a tiered guardrail audit is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredGuardrailAudit:
    """One tiered guardrail audit, with what the planners need to act on it."""

    code: str
    name: str
    pinned: bool
    reviewer: str
    quantity: int
    window_days: int
    version: int
    limit: int
    budget: float
    status: TieredGuardrailAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredGuardrailAuditStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredGuardrailAuditStatus) -> bool:
        match self.status:
            case TieredGuardrailAuditStatus.IDLE:
                match next_:
                    case TieredGuardrailAuditStatus.DRAINING | TieredGuardrailAuditStatus.STOPPED:
                        return True
                return False
            case TieredGuardrailAuditStatus.WARMING:
                match next_:
                    case TieredGuardrailAuditStatus.DRAINING | TieredGuardrailAuditStatus.STOPPED:
                        return True
                return False
            case TieredGuardrailAuditStatus.READY:
                match next_:
                    case TieredGuardrailAuditStatus.DRAINING | TieredGuardrailAuditStatus.STOPPED:
                        return True
                return False
            case TieredGuardrailAuditStatus.DRAINING:
                match next_:
                    case TieredGuardrailAuditStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredGuardrailAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered guardrail audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'tiered guardrail audit'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.budget * float(self.version), 2)

    def copy(self) -> TieredGuardrailAudit:
        return TieredGuardrailAudit(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            reviewer=self.reviewer,
            quantity=self.quantity,
            window_days=self.window_days,
            version=self.version,
            limit=self.limit,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_guardrail_audit(code: str, name: str) -> TieredGuardrailAudit:
    """Starts a tiered guardrail audit in status idle."""
    return TieredGuardrailAudit(
        code=code,
        name=name,
        pinned=False,
        reviewer="",
        quantity=0,
        window_days=0,
        version=0,
        limit=0,
        budget=0.0,
        status=TieredGuardrailAuditStatus.IDLE,
    )


class TieredGuardrailAuditRule(Protocol):
    """A rule a tiered guardrail audit must pass. Check returns its problems, or none."""

    def check(self, item: TieredGuardrailAudit) -> list[str]: ...


@dataclass
class TieredGuardrailAuditRequiredCodeRule:
    message: str

    def check(self, item: TieredGuardrailAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredGuardrailAuditReviewerLengthRule:
    max_length: int

    def check(self, item: TieredGuardrailAudit) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredGuardrailAuditNameLengthRule:
    max_length: int

    def check(self, item: TieredGuardrailAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredGuardrailAuditCodePrefixRule:
    prefix: str

    def check(self, item: TieredGuardrailAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredGuardrailAuditValidator:
    """Runs every rule of a tiered guardrail audit."""

    rules: list[TieredGuardrailAuditRule]

    def validate(self, item: TieredGuardrailAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredGuardrailAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredGuardrailAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_guardrail_audit_validator() -> TieredGuardrailAuditValidator:
    return TieredGuardrailAuditValidator(
        rules=[TieredGuardrailAuditRequiredCodeRule(message="tiered guardrail audit needs this field"), TieredGuardrailAuditReviewerLengthRule(max_length=1000), TieredGuardrailAuditNameLengthRule(max_length=86400), TieredGuardrailAuditCodePrefixRule(prefix="REF")],
    )


class TieredGuardrailAuditStore(Protocol):
    """Keeps tiered guardrail audits by code."""

    def find(self, code: str) -> TieredGuardrailAudit | None: ...

    def save(self, item: TieredGuardrailAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredGuardrailAudit]: ...


@dataclass
class MemoryTieredGuardrailAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredGuardrailAudit]
    order: list[str]

    def find(self, code: str) -> TieredGuardrailAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredGuardrailAudit) -> None:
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

    def list(self) -> list[TieredGuardrailAudit]:
        out: list[TieredGuardrailAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_guardrail_audit_store() -> TieredGuardrailAuditStore:
    return MemoryTieredGuardrailAuditStore(items={}, order=[])


@dataclass
class CachedTieredGuardrailAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredGuardrailAuditStore
    entries: dict[str, TieredGuardrailAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredGuardrailAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredGuardrailAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredGuardrailAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredGuardrailAudit]:
        return self.inner.list()


def new_cached_tiered_guardrail_audit_store(
    inner: MemoryTieredGuardrailAuditStore,
    ttl: int,
    clock: Clock,
) -> TieredGuardrailAuditStore:
    return CachedTieredGuardrailAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredGuardrailAuditQuery:
    """Selects tiered guardrail audits. Empty fields match all."""

    name: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredGuardrailAudit) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredGuardrailAudit]) -> list[TieredGuardrailAudit]:
        matched: list[TieredGuardrailAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_guardrail_audits(
    store: TieredGuardrailAuditStore,
    query: TieredGuardrailAuditQuery,
) -> list[TieredGuardrailAudit]:
    return query.apply(store.list())


class TieredGuardrailAuditFactor(Protocol):
    """One step of the tiered guardrail audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredGuardrailAudit, value: float) -> float: ...


@dataclass
class TieredGuardrailAuditVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: TieredGuardrailAudit, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class CapTieredGuardrailAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredGuardrailAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredTieredGuardrailAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredGuardrailAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingTieredGuardrailAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredGuardrailAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredGuardrailAuditEngine:
    """Runs the tiered guardrail audit steps in order and keeps a trace of each."""

    steps: list[TieredGuardrailAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredGuardrailAudit) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[TieredGuardrailAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_guardrail_audit_engine() -> TieredGuardrailAuditEngine:
    return TieredGuardrailAuditEngine(
        steps=[TieredGuardrailAuditVersionOffsetAdjuster(weight=1.17), CapTieredGuardrailAuditAdjuster(cap=31180.0), TieredTieredGuardrailAuditAdjuster(bounds=[566.0, 1998.0, 9441.0], rates=[0.89, 0.91, 1.11]), RoundingTieredGuardrailAuditAdjuster(step=0.05)],
        trace=[],
        floor=2.6,
        ceiling=98921.6,
    )


@dataclass
class TieredGuardrailAuditView:
    """How screens and exports show a tiered guardrail audit."""

    code: str
    name: str
    pinned: str
    reviewer: str
    quantity_text: str
    window_days_text: str
    version_text: str
    limit: str
    budget: str
    status_label: str


def to_tiered_guardrail_audit_view(item: TieredGuardrailAudit) -> TieredGuardrailAuditView:
    return TieredGuardrailAuditView(
        code=item.code,
        name=item.name,
        pinned=f"{item.pinned}",
        reviewer=item.reviewer,
        quantity_text=str(item.quantity),
        window_days_text=str(item.window_days),
        version_text=str(item.version),
        limit=str(item.limit),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_guardrail_audit_views(items: list[TieredGuardrailAudit]) -> list[TieredGuardrailAuditView]:
    views: list[TieredGuardrailAuditView] = []
    for item in items:
        views.append(to_tiered_guardrail_audit_view(item))
    return views


def sum_tiered_guardrail_audit_view(view: TieredGuardrailAuditView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_window_days = int(view.window_days_text)
    parsed_version = int(view.version_text)
    return float(parsed_quantity) + float(parsed_window_days) + float(parsed_version)


@dataclass
class TieredGuardrailAuditReport:
    """Totals of tiered guardrail audits by name."""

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


def build_tiered_guardrail_audit_report(
    title: str,
    items: list[TieredGuardrailAudit],
    clock: Clock,
) -> TieredGuardrailAuditReport:
    groups: dict[str, list[TieredGuardrailAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredGuardrailAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return TieredGuardrailAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredGuardrailAuditService:
    """Moves tiered guardrail audits through their life cycle and keeps a journal of what it did."""

    store: TieredGuardrailAuditStore
    validator: TieredGuardrailAuditValidator
    clock: Clock
    journal: list[str]
    engine: TieredGuardrailAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered guardrail audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredGuardrailAuditStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered guardrail audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredGuardrailAuditStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered guardrail audit {code} not found")
        result = self.engine.compute(item)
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


def new_tiered_guardrail_audit_service(
    store: TieredGuardrailAuditStore,
    clock: Clock,
) -> TieredGuardrailAuditService:
    return TieredGuardrailAuditService(
        store=store,
        validator=default_tiered_guardrail_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_guardrail_audit_engine(),
    )


def tiered_guardrail_audit_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_tiered_guardrail_audit_code(code: str) -> str:
    """Puts a tiered guardrail audit code in its canonical TGA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TGA-"):
        return clean
    return f"TGA-{clean.replace(' ', '-')}"
