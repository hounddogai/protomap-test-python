"""Legacy guardrail audits: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class LegacyGuardrailAuditStatus(StrEnum):
    """Where a legacy guardrail audit is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyGuardrailAudit:
    """One legacy guardrail audit, with what the planners need to act on it."""

    code: str
    label: str
    discount: float
    sequence: int
    source: str
    owner_id: str
    rate: float
    priority: int
    bytes_scanned: int
    revision: int
    status: LegacyGuardrailAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyGuardrailAuditStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyGuardrailAuditStatus) -> bool:
        match self.status:
            case LegacyGuardrailAuditStatus.IDLE:
                return next_ == LegacyGuardrailAuditStatus.WARMING or next_ == LegacyGuardrailAuditStatus.DRAINING
            case LegacyGuardrailAuditStatus.WARMING:
                return next_ == LegacyGuardrailAuditStatus.DRAINING
            case LegacyGuardrailAuditStatus.READY:
                match next_:
                    case LegacyGuardrailAuditStatus.DRAINING | LegacyGuardrailAuditStatus.STOPPED:
                        return True
                return False
            case LegacyGuardrailAuditStatus.DRAINING:
                match next_:
                    case LegacyGuardrailAuditStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyGuardrailAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy guardrail audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_total(self) -> float:
        return round(float(self.priority) * self.discount, 2)

    def copy(self) -> LegacyGuardrailAudit:
        return LegacyGuardrailAudit(
            code=self.code,
            label=self.label,
            discount=self.discount,
            sequence=self.sequence,
            source=self.source,
            owner_id=self.owner_id,
            rate=self.rate,
            priority=self.priority,
            bytes_scanned=self.bytes_scanned,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_legacy_guardrail_audit(code: str, label: str) -> LegacyGuardrailAudit:
    """Starts a legacy guardrail audit in status idle."""
    return LegacyGuardrailAudit(
        code=code,
        label=label,
        discount=0.0,
        sequence=0,
        source="",
        owner_id="",
        rate=0.0,
        priority=0,
        bytes_scanned=0,
        revision=0,
        status=LegacyGuardrailAuditStatus.IDLE,
    )


class LegacyGuardrailAuditRule(Protocol):
    """A rule a legacy guardrail audit must pass. Check returns its problems, or none."""

    def check(self, item: LegacyGuardrailAudit) -> list[str]: ...


@dataclass
class LegacyGuardrailAuditRequiredOwnerIdRule:
    message: str

    def check(self, item: LegacyGuardrailAudit) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyGuardrailAuditAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LegacyGuardrailAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class LegacyGuardrailAuditRequiredSourceRule:
    message: str

    def check(self, item: LegacyGuardrailAudit) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyGuardrailAuditCodeLengthRule:
    max_length: int

    def check(self, item: LegacyGuardrailAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyGuardrailAuditOwnerIdLengthRule:
    max_length: int

    def check(self, item: LegacyGuardrailAudit) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyGuardrailAuditValidator:
    """Runs every rule of a legacy guardrail audit."""

    rules: list[LegacyGuardrailAuditRule]

    def validate(self, item: LegacyGuardrailAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyGuardrailAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyGuardrailAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_guardrail_audit_validator() -> LegacyGuardrailAuditValidator:
    return LegacyGuardrailAuditValidator(
        rules=[LegacyGuardrailAuditRequiredOwnerIdRule(message="legacy guardrail audit needs this field"), LegacyGuardrailAuditAllowedCodeRule(allowed=[]), LegacyGuardrailAuditRequiredSourceRule(message="legacy guardrail audit needs a value"), LegacyGuardrailAuditCodeLengthRule(max_length=86400), LegacyGuardrailAuditOwnerIdLengthRule(max_length=3600)],
    )


class LegacyGuardrailAuditStore(Protocol):
    """Keeps legacy guardrail audits by code."""

    def find(self, code: str) -> LegacyGuardrailAudit | None: ...

    def save(self, item: LegacyGuardrailAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyGuardrailAudit]: ...


@dataclass
class MemoryLegacyGuardrailAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyGuardrailAudit]
    order: list[str]

    def find(self, code: str) -> LegacyGuardrailAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyGuardrailAudit) -> None:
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

    def list(self) -> list[LegacyGuardrailAudit]:
        out: list[LegacyGuardrailAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_guardrail_audit_store() -> LegacyGuardrailAuditStore:
    return MemoryLegacyGuardrailAuditStore(items={}, order=[])


@dataclass
class CachedLegacyGuardrailAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyGuardrailAuditStore
    entries: dict[str, LegacyGuardrailAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyGuardrailAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyGuardrailAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyGuardrailAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyGuardrailAudit]:
        return self.inner.list()


def new_cached_legacy_guardrail_audit_store(
    inner: MemoryLegacyGuardrailAuditStore,
    ttl: int,
    clock: Clock,
) -> LegacyGuardrailAuditStore:
    return CachedLegacyGuardrailAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyGuardrailAuditQuery:
    """Selects legacy guardrail audits. Empty fields match all."""

    source: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyGuardrailAudit) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyGuardrailAudit]) -> list[LegacyGuardrailAudit]:
        matched: list[LegacyGuardrailAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_guardrail_audits(
    store: LegacyGuardrailAuditStore,
    query: LegacyGuardrailAuditQuery,
) -> list[LegacyGuardrailAudit]:
    return query.apply(store.list())


class LegacyGuardrailAuditFactor(Protocol):
    """One step of the legacy guardrail audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyGuardrailAudit, value: float) -> float: ...


@dataclass
class TieredLegacyGuardrailAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyGuardrailAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingLegacyGuardrailAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyGuardrailAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedLegacyGuardrailAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyGuardrailAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyGuardrailAuditEngine:
    """Runs the legacy guardrail audit steps in order and keeps a trace of each."""

    steps: list[LegacyGuardrailAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyGuardrailAudit) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyGuardrailAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_guardrail_audit_engine(flags: Registry) -> LegacyGuardrailAuditEngine:
    return LegacyGuardrailAuditEngine(
        steps=[TieredLegacyGuardrailAuditAdjuster(bounds=[1951.0, 3908.0, 9992.0], rates=[0.9, 0.81, 1.12]), RoundingLegacyGuardrailAuditAdjuster(step=1.0), FlaggedLegacyGuardrailAuditAdjuster(flags=flags, flag="legacy-guardrail-audit-scheduled", percent=8.6)],
        trace=[],
        floor=3.2,
        ceiling=60280.9,
    )


@dataclass
class LegacyGuardrailAuditView:
    """How screens and exports show a legacy guardrail audit."""

    code: str
    label: str
    discount_text: str
    sequence: str
    source: str
    owner_id_text: str
    rate: str
    priority: str
    bytes_scanned: str
    revision: str
    status_label: str


def to_legacy_guardrail_audit_view(item: LegacyGuardrailAudit) -> LegacyGuardrailAuditView:
    return LegacyGuardrailAuditView(
        code=truncate(item.code, 120),
        label=item.label,
        discount_text=format(item.discount, ".2f"),
        sequence=str(item.sequence),
        source=item.source,
        owner_id_text=truncate(item.owner_id, 64),
        rate=format(item.rate, ".2f"),
        priority=str(item.priority),
        bytes_scanned=str(item.bytes_scanned),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_guardrail_audit_views(items: list[LegacyGuardrailAudit]) -> list[LegacyGuardrailAuditView]:
    views: list[LegacyGuardrailAuditView] = []
    for item in items:
        views.append(to_legacy_guardrail_audit_view(item))
    return views


def sum_legacy_guardrail_audit_view(view: LegacyGuardrailAuditView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_sequence = int(view.sequence)
    parsed_rate = float(view.rate)
    return parsed_discount + float(parsed_sequence) + parsed_rate


@dataclass
class LegacyGuardrailAuditWorkflow:
    """Moves legacy guardrail audits through their life cycle and keeps a journal of what it did."""

    store: LegacyGuardrailAuditStore
    validator: LegacyGuardrailAuditValidator
    clock: Clock
    journal: list[str]
    engine: LegacyGuardrailAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy guardrail audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyGuardrailAuditStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy guardrail audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyGuardrailAuditStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy guardrail audit {code} not found")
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


def new_legacy_guardrail_audit_workflow(
    store: LegacyGuardrailAuditStore,
    clock: Clock,
    flags: Registry,
) -> LegacyGuardrailAuditWorkflow:
    return LegacyGuardrailAuditWorkflow(
        store=store,
        validator=default_legacy_guardrail_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_guardrail_audit_engine(flags),
    )


def legacy_guardrail_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24124.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24124.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_guardrail_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
