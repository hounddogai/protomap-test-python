"""Legacy cursor audits: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LegacyCursorAuditStatus(StrEnum):
    """Where a legacy cursor audit is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyCursorAudit:
    """A legacy cursor audit. Its code is unique within a tenant."""

    code: str
    name: str
    expires_at: int
    sequence: int
    amount: float
    priority: int
    job_id: str
    status: LegacyCursorAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCursorAuditStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyCursorAuditStatus) -> bool:
        match self.status:
            case LegacyCursorAuditStatus.OPEN:
                match next_:
                    case LegacyCursorAuditStatus.REOPENED:
                        return True
                return False
            case LegacyCursorAuditStatus.IN_REVIEW:
                return next_ == LegacyCursorAuditStatus.ARCHIVED
            case LegacyCursorAuditStatus.RESOLVED:
                return next_ == LegacyCursorAuditStatus.REOPENED or next_ == LegacyCursorAuditStatus.ARCHIVED
            case LegacyCursorAuditStatus.REOPENED:
                return next_ == LegacyCursorAuditStatus.ARCHIVED
        return False

    def move_to(self, next_: LegacyCursorAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy cursor audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'legacy cursor audit'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.priority) * float(self.sequence), 2)

    def copy(self) -> LegacyCursorAudit:
        return LegacyCursorAudit(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            sequence=self.sequence,
            amount=self.amount,
            priority=self.priority,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_cursor_audit(code: str, name: str) -> LegacyCursorAudit:
    """Starts a legacy cursor audit in status open."""
    return LegacyCursorAudit(
        code=code,
        name=name,
        expires_at=0,
        sequence=0,
        amount=0.0,
        priority=0,
        job_id="",
        status=LegacyCursorAuditStatus.OPEN,
    )


class LegacyCursorAuditRule(Protocol):
    """A rule a legacy cursor audit must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCursorAudit) -> list[str]: ...


@dataclass
class LegacyCursorAuditCodePrefixRule:
    prefix: str

    def check(self, item: LegacyCursorAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyCursorAuditNameLengthRule:
    max_length: int

    def check(self, item: LegacyCursorAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCursorAuditAllowedNameRule:
    allowed: list[str]

    def check(self, item: LegacyCursorAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is not allowed"]
        return []


@dataclass
class LegacyCursorAuditPriorityRangeRule:
    min: int
    max: int

    def check(self, item: LegacyCursorAudit) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyCursorAuditValidator:
    """Runs every rule of a legacy cursor audit."""

    rules: list[LegacyCursorAuditRule]

    def validate(self, item: LegacyCursorAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyCursorAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCursorAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_cursor_audit_validator() -> LegacyCursorAuditValidator:
    return LegacyCursorAuditValidator(
        rules=[LegacyCursorAuditCodePrefixRule(prefix="REF"), LegacyCursorAuditNameLengthRule(max_length=3600), LegacyCursorAuditAllowedNameRule(allowed=["scheduled"]), LegacyCursorAuditPriorityRangeRule(min=64, max=3600)],
    )


class LegacyCursorAuditStore(Protocol):
    """Keeps legacy cursor audits by code."""

    def find(self, code: str) -> LegacyCursorAudit | None: ...

    def save(self, item: LegacyCursorAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyCursorAudit]: ...


@dataclass
class MemoryLegacyCursorAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyCursorAudit]
    order: list[str]

    def find(self, code: str) -> LegacyCursorAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyCursorAudit) -> None:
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

    def list(self) -> list[LegacyCursorAudit]:
        out: list[LegacyCursorAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_cursor_audit_store() -> LegacyCursorAuditStore:
    return MemoryLegacyCursorAuditStore(items={}, order=[])


@dataclass
class CachedLegacyCursorAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyCursorAuditStore
    entries: dict[str, LegacyCursorAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyCursorAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyCursorAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyCursorAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyCursorAudit]:
        return self.inner.list()


def new_cached_legacy_cursor_audit_store(
    inner: MemoryLegacyCursorAuditStore,
    ttl: int,
    clock: Clock,
) -> LegacyCursorAuditStore:
    return CachedLegacyCursorAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class LegacyCursorAuditQuery:
    """Selects legacy cursor audits. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyCursorAudit) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyCursorAudit]) -> list[LegacyCursorAudit]:
        matched: list[LegacyCursorAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_cursor_audits(
    store: LegacyCursorAuditStore,
    query: LegacyCursorAuditQuery,
) -> list[LegacyCursorAudit]:
    return query.apply(store.list())


class LegacyCursorAuditModifier(Protocol):
    """One step of the legacy cursor audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyCursorAudit, value: float) -> float: ...


@dataclass
class RoundingLegacyCursorAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyCursorAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedLegacyCursorAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyCursorAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentLegacyCursorAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyCursorAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacyCursorAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyCursorAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumLegacyCursorAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyCursorAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredLegacyCursorAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyCursorAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyCursorAuditEngine:
    """Runs the legacy cursor audit steps in order and keeps a trace of each."""

    steps: list[LegacyCursorAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyCursorAudit) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[LegacyCursorAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_cursor_audit_engine(flags: Registry) -> LegacyCursorAuditEngine:
    return LegacyCursorAuditEngine(
        steps=[RoundingLegacyCursorAuditAdjuster(step=0.5), FlaggedLegacyCursorAuditAdjuster(flags=flags, flag="legacy-cursor-audit-seasonal", percent=7.2), PercentLegacyCursorAuditAdjuster(percent=-8.0), CapLegacyCursorAuditAdjuster(cap=6151.0), MinimumLegacyCursorAuditAdjuster(minimum=43.9), TieredLegacyCursorAuditAdjuster(bounds=[7595.0, 8985.0], rates=[1.13, 0.85])],
        trace=[],
        floor=3.5,
        ceiling=65532.4,
    )


@dataclass
class LegacyCursorAuditView:
    """How screens and exports show a legacy cursor audit."""

    code_text: str
    name: str
    expires_at_text: str
    sequence: str
    amount: str
    priority: str
    job_id: str
    status_label: str


def to_legacy_cursor_audit_view(item: LegacyCursorAudit) -> LegacyCursorAuditView:
    return LegacyCursorAuditView(
        code_text=truncate(item.code, 64),
        name=item.name,
        expires_at_text=str(item.expires_at),
        sequence=str(item.sequence),
        amount=format(item.amount, ".2f"),
        priority=str(item.priority),
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_cursor_audit_views(items: list[LegacyCursorAudit]) -> list[LegacyCursorAuditView]:
    views: list[LegacyCursorAuditView] = []
    for item in items:
        views.append(to_legacy_cursor_audit_view(item))
    return views


def sum_legacy_cursor_audit_view(view: LegacyCursorAuditView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_sequence = int(view.sequence)
    parsed_amount = float(view.amount)
    return float(parsed_expires_at) + float(parsed_sequence) + parsed_amount


@dataclass
class LegacyCursorAuditManager:
    """Moves legacy cursor audits through their life cycle and keeps a journal of what it did."""

    store: LegacyCursorAuditStore
    validator: LegacyCursorAuditValidator
    clock: Clock
    journal: list[str]
    engine: LegacyCursorAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy cursor audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyCursorAuditStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy cursor audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyCursorAuditStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy cursor audit {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_legacy_cursor_audit_manager(
    store: LegacyCursorAuditStore,
    clock: Clock,
    flags: Registry,
) -> LegacyCursorAuditManager:
    return LegacyCursorAuditManager(
        store=store,
        validator=default_legacy_cursor_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_cursor_audit_engine(flags),
    )


def probe_legacy_cursor_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-cursor-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_cursor_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 67506.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 67506.0:
            break
        spent += amount
        accepted += 1
    return accepted
