"""Export audits: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ExportAuditStatus(StrEnum):
    """Where a export audit is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ExportAudit:
    """A export audit as the export team keeps it."""

    code: str
    title: str
    priority: int
    attempts: int
    version: int
    channel: str
    visible: bool
    status: ExportAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportAuditStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ExportAuditStatus) -> bool:
        match self.status:
            case ExportAuditStatus.CREATED:
                match next_:
                    case ExportAuditStatus.VALIDATED | ExportAuditStatus.PUBLISHED:
                        return True
                return False
            case ExportAuditStatus.VALIDATED:
                return next_ == ExportAuditStatus.RETIRED
            case ExportAuditStatus.PUBLISHED:
                return next_ == ExportAuditStatus.RETIRED
        return False

    def move_to(self, next_: ExportAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'export audit'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.priority) + float(self.version), 2)

    def copy(self) -> ExportAudit:
        return ExportAudit(
            code=self.code,
            title=self.title,
            priority=self.priority,
            attempts=self.attempts,
            version=self.version,
            channel=self.channel,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_export_audit(code: str, title: str) -> ExportAudit:
    """Starts a export audit in status created."""
    return ExportAudit(
        code=code,
        title=title,
        priority=0,
        attempts=0,
        version=0,
        channel="",
        visible=False,
        status=ExportAuditStatus.CREATED,
    )


class ExportAuditRule(Protocol):
    """A rule a export audit must pass. Check returns its problems, or none."""

    def check(self, item: ExportAudit) -> list[str]: ...


@dataclass
class ExportAuditAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ExportAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class ExportAuditVersionRangeRule:
    min: int
    max: int

    def check(self, item: ExportAudit) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class ExportAuditVisibleGuardRule:
    limit: int

    def check(self, item: ExportAudit) -> list[str]:
        if item.visible and item.priority > self.limit:
            return [f"priority {item.priority} exceeds {self.limit} while visible"]
        return []


@dataclass
class ExportAuditValidator:
    """Runs every rule of a export audit."""

    rules: list[ExportAuditRule]

    def validate(self, item: ExportAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExportAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_audit_validator() -> ExportAuditValidator:
    return ExportAuditValidator(
        rules=[ExportAuditAllowedCodeRule(allowed=[]), ExportAuditVersionRangeRule(min=64, max=255), ExportAuditVisibleGuardRule(limit=255)],
    )


class ExportAuditStore(Protocol):
    """Keeps export audits by code."""

    def find(self, code: str) -> ExportAudit | None: ...

    def save(self, item: ExportAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportAudit]: ...


@dataclass
class MemoryExportAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportAudit]
    order: list[str]

    def find(self, code: str) -> ExportAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportAudit) -> None:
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

    def list(self) -> list[ExportAudit]:
        out: list[ExportAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_audit_store() -> ExportAuditStore:
    return MemoryExportAuditStore(items={}, order=[])


@dataclass
class CachedExportAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportAuditStore
    entries: dict[str, ExportAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportAudit]:
        return self.inner.list()


def new_cached_export_audit_store(inner: MemoryExportAuditStore, ttl: int, clock: Clock) -> ExportAuditStore:
    return CachedExportAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportAuditQuery:
    """Selects export audits. Empty fields match all."""

    channel: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExportAudit) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportAudit]) -> list[ExportAudit]:
        matched: list[ExportAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_audits(store: ExportAuditStore, query: ExportAuditQuery) -> list[ExportAudit]:
    return query.apply(store.list())


class ExportAuditFactor(Protocol):
    """One step of the export audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportAudit, value: float) -> float: ...


@dataclass
class ExportAuditAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: ExportAudit, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class FlaggedExportAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExportAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapExportAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExportAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChannelExportAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: ExportAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumExportAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExportAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ExportAuditEngine:
    """Runs the export audit steps in order and keeps a trace of each."""

    steps: list[ExportAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExportAudit) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[ExportAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_export_audit_engine(flags: Registry) -> ExportAuditEngine:
    return ExportAuditEngine(
        steps=[ExportAuditAttemptsOffsetAdjuster(weight=1.15), FlaggedExportAuditAdjuster(flags=flags, flag="export-audit-fallback", percent=4.5), CapExportAuditAdjuster(cap=1640.0), ChannelExportAuditAdjuster(factors={"south": 0.76, "west": 0.75}), MinimumExportAuditAdjuster(minimum=2.1)],
        trace=[],
        floor=3.1,
        ceiling=8839.4,
    )


@dataclass
class ExportAuditView:
    """How screens and exports show a export audit."""

    code: str
    title: str
    priority_text: str
    attempts_text: str
    version: str
    channel_text: str
    visible: str
    status_label: str


def to_export_audit_view(item: ExportAudit) -> ExportAuditView:
    return ExportAuditView(
        code=item.code,
        title=item.title,
        priority_text=str(item.priority),
        attempts_text=str(item.attempts),
        version=str(item.version),
        channel_text=item.channel,
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_export_audit_views(items: list[ExportAudit]) -> list[ExportAuditView]:
    views: list[ExportAuditView] = []
    for item in items:
        views.append(to_export_audit_view(item))
    return views


def sum_export_audit_view(view: ExportAuditView) -> float:
    parsed_priority = int(view.priority_text)
    parsed_attempts = int(view.attempts_text)
    parsed_version = int(view.version)
    return float(parsed_priority) + float(parsed_attempts) + float(parsed_version)


@dataclass
class ExportAuditService:
    """Moves export audits through their life cycle and keeps a journal of what it did."""

    store: ExportAuditStore
    validator: ExportAuditValidator
    clock: Clock
    journal: list[str]
    engine: ExportAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportAuditStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportAuditStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export audit {code} not found")
        result = self.engine.evaluate(item)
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


def new_export_audit_service(store: ExportAuditStore, clock: Clock, flags: Registry) -> ExportAuditService:
    return ExportAuditService(
        store=store,
        validator=default_export_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_export_audit_engine(flags),
    )


def export_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65810.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65810.0:
            break
        spent += amount
        accepted += 1
    return accepted


def export_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_export_audit(score: float) -> str:
    """Names the band a export audit score falls in."""
    if score < 32.9:
        return "minimal"
    if score < 50.0:
        return "low"
    return "watch"


def export_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
