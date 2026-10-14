"""Manual parameter audits: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualParameterAuditStatus(StrEnum):
    """Where a manual parameter audit is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualParameterAudit:
    """A manual parameter audit. Its code is unique within a tenant."""

    code: str
    title: str
    pinned: bool
    notes: str
    quantity: int
    status: ManualParameterAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualParameterAuditStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualParameterAuditStatus) -> bool:
        match self.status:
            case ManualParameterAuditStatus.IDLE:
                match next_:
                    case ManualParameterAuditStatus.DRAINING:
                        return True
                return False
            case ManualParameterAuditStatus.WARMING:
                return next_ == ManualParameterAuditStatus.DRAINING or next_ == ManualParameterAuditStatus.STOPPED
            case ManualParameterAuditStatus.READY:
                match next_:
                    case ManualParameterAuditStatus.DRAINING | ManualParameterAuditStatus.STOPPED:
                        return True
                return False
            case ManualParameterAuditStatus.DRAINING:
                match next_:
                    case ManualParameterAuditStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualParameterAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual parameter audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> ManualParameterAudit:
        return ManualParameterAudit(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            notes=self.notes,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_parameter_audit(code: str, title: str) -> ManualParameterAudit:
    """Starts a manual parameter audit in status idle."""
    return ManualParameterAudit(
        code=code,
        title=title,
        pinned=False,
        notes="",
        quantity=0,
        status=ManualParameterAuditStatus.IDLE,
    )


class ManualParameterAuditRule(Protocol):
    """A rule a manual parameter audit must pass. Check returns its problems, or none."""

    def check(self, item: ManualParameterAudit) -> list[str]: ...


@dataclass
class ManualParameterAuditRequiredNotesRule:
    message: str

    def check(self, item: ManualParameterAudit) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualParameterAuditPinnedGuardRule:
    limit: int

    def check(self, item: ManualParameterAudit) -> list[str]:
        if item.pinned and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ManualParameterAuditQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ManualParameterAudit) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualParameterAuditTitleLengthRule:
    max_length: int

    def check(self, item: ManualParameterAudit) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualParameterAuditAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualParameterAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class ManualParameterAuditCodePrefixRule:
    prefix: str

    def check(self, item: ManualParameterAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualParameterAuditValidator:
    """Runs every rule of a manual parameter audit."""

    rules: list[ManualParameterAuditRule]

    def validate(self, item: ManualParameterAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualParameterAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualParameterAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_parameter_audit_validator() -> ManualParameterAuditValidator:
    return ManualParameterAuditValidator(
        rules=[ManualParameterAuditRequiredNotesRule(message="manual parameter audit needs a value"), ManualParameterAuditPinnedGuardRule(limit=1000), ManualParameterAuditQuantityRangeRule(min=16, max=1000), ManualParameterAuditTitleLengthRule(max_length=255), ManualParameterAuditAllowedCodeRule(allowed=["tiered", "pending", "adaptive"]), ManualParameterAuditCodePrefixRule(prefix="REF")],
    )


class ManualParameterAuditStore(Protocol):
    """Keeps manual parameter audits by code."""

    def find(self, code: str) -> ManualParameterAudit | None: ...

    def save(self, item: ManualParameterAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualParameterAudit]: ...


@dataclass
class MemoryManualParameterAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualParameterAudit]
    order: list[str]

    def find(self, code: str) -> ManualParameterAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualParameterAudit) -> None:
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

    def list(self) -> list[ManualParameterAudit]:
        out: list[ManualParameterAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_parameter_audit_store() -> ManualParameterAuditStore:
    return MemoryManualParameterAuditStore(items={}, order=[])


@dataclass
class CachedManualParameterAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualParameterAuditStore
    entries: dict[str, ManualParameterAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualParameterAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualParameterAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualParameterAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualParameterAudit]:
        return self.inner.list()


def new_cached_manual_parameter_audit_store(
    inner: MemoryManualParameterAuditStore,
    ttl: int,
    clock: Clock,
) -> ManualParameterAuditStore:
    return CachedManualParameterAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualParameterAuditQuery:
    """Selects manual parameter audits. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualParameterAudit) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualParameterAudit]) -> list[ManualParameterAudit]:
        matched: list[ManualParameterAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_parameter_audits(
    store: ManualParameterAuditStore,
    query: ManualParameterAuditQuery,
) -> list[ManualParameterAudit]:
    return query.apply(store.list())


@dataclass
class ManualParameterAuditView:
    """How screens and exports show a manual parameter audit."""

    code_text: str
    title: str
    pinned: str
    notes_text: str
    quantity: str
    status_label: str


def to_manual_parameter_audit_view(item: ManualParameterAudit) -> ManualParameterAuditView:
    return ManualParameterAuditView(
        code_text=item.code,
        title=item.title,
        pinned=f"{item.pinned}",
        notes_text=item.notes,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_manual_parameter_audit_views(items: list[ManualParameterAudit]) -> list[ManualParameterAuditView]:
    views: list[ManualParameterAuditView] = []
    for item in items:
        views.append(to_manual_parameter_audit_view(item))
    return views


def sum_manual_parameter_audit_view(view: ManualParameterAuditView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


@dataclass
class ManualParameterAuditReport:
    """Totals of manual parameter audits by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_manual_parameter_audit_report(
    title: str,
    items: list[ManualParameterAudit],
    clock: Clock,
) -> ManualParameterAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualParameterAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualParameterAuditWorkflow:
    """Moves manual parameter audits through their life cycle and keeps a journal of what it did."""

    store: ManualParameterAuditStore
    validator: ManualParameterAuditValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual parameter audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualParameterAuditStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual parameter audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualParameterAuditStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_manual_parameter_audit_workflow(
    store: ManualParameterAuditStore,
    clock: Clock,
) -> ManualParameterAuditWorkflow:
    return ManualParameterAuditWorkflow(
        store=store,
        validator=default_manual_parameter_audit_validator(),
        clock=clock,
        journal=[],
    )


def manual_parameter_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_manual_parameter_audit_code(code: str) -> str:
    """Puts a manual parameter audit code in its canonical MPA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MPA-"):
        return clean
    return f"MPA-{clean.replace(' ', '-')}"


def classify_manual_parameter_audit(score: float) -> str:
    """Names the band a manual parameter audit score falls in."""
    if score < 53.1:
        return "critical"
    if score < 92.9:
        return "minimal"
    return "watch"


def manual_parameter_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
