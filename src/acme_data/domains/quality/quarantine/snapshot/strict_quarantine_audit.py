"""Strict quarantine audits: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictQuarantineAuditStatus(StrEnum):
    """Where a strict quarantine audit is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictQuarantineAudit:
    """One strict quarantine audit, with what the planners need to act on it."""

    code: str
    name: str
    category: str
    segment: str
    active: bool
    label: str
    score: float
    status: StrictQuarantineAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictQuarantineAuditStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictQuarantineAuditStatus) -> bool:
        match self.status:
            case StrictQuarantineAuditStatus.PROPOSED:
                return next_ == StrictQuarantineAuditStatus.APPROVED or next_ == StrictQuarantineAuditStatus.WITHDRAWN
            case StrictQuarantineAuditStatus.APPROVED:
                match next_:
                    case StrictQuarantineAuditStatus.REJECTED | StrictQuarantineAuditStatus.WITHDRAWN:
                        return True
                return False
            case StrictQuarantineAuditStatus.REJECTED:
                return next_ == StrictQuarantineAuditStatus.WITHDRAWN
        return False

    def move_to(self, next_: StrictQuarantineAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict quarantine audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'strict quarantine audit'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> StrictQuarantineAudit:
        return StrictQuarantineAudit(
            code=self.code,
            name=self.name,
            category=self.category,
            segment=self.segment,
            active=self.active,
            label=self.label,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_strict_quarantine_audit(code: str, name: str) -> StrictQuarantineAudit:
    """Starts a strict quarantine audit in status proposed."""
    return StrictQuarantineAudit(
        code=code,
        name=name,
        category="",
        segment="",
        active=False,
        label="",
        score=0.0,
        status=StrictQuarantineAuditStatus.PROPOSED,
    )


class StrictQuarantineAuditRule(Protocol):
    """A rule a strict quarantine audit must pass. Check returns its problems, or none."""

    def check(self, item: StrictQuarantineAudit) -> list[str]: ...


@dataclass
class StrictQuarantineAuditRequiredCategoryRule:
    message: str

    def check(self, item: StrictQuarantineAudit) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictQuarantineAuditAllowedNameRule:
    allowed: list[str]

    def check(self, item: StrictQuarantineAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is unknown"]
        return []


@dataclass
class StrictQuarantineAuditCodePrefixRule:
    prefix: str

    def check(self, item: StrictQuarantineAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictQuarantineAuditSegmentLengthRule:
    max_length: int

    def check(self, item: StrictQuarantineAudit) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictQuarantineAuditCategoryLengthRule:
    max_length: int

    def check(self, item: StrictQuarantineAudit) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictQuarantineAuditNameLengthRule:
    max_length: int

    def check(self, item: StrictQuarantineAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictQuarantineAuditValidator:
    """Runs every rule of a strict quarantine audit."""

    rules: list[StrictQuarantineAuditRule]

    def validate(self, item: StrictQuarantineAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictQuarantineAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictQuarantineAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_quarantine_audit_validator() -> StrictQuarantineAuditValidator:
    return StrictQuarantineAuditValidator(
        rules=[StrictQuarantineAuditRequiredCategoryRule(message="strict quarantine audit needs an entry"), StrictQuarantineAuditAllowedNameRule(allowed=["adaptive", "manual"]), StrictQuarantineAuditCodePrefixRule(prefix="REF"), StrictQuarantineAuditSegmentLengthRule(max_length=64), StrictQuarantineAuditCategoryLengthRule(max_length=255), StrictQuarantineAuditNameLengthRule(max_length=1000)],
    )


class StrictQuarantineAuditStore(Protocol):
    """Keeps strict quarantine audits by code."""

    def find(self, code: str) -> StrictQuarantineAudit | None: ...

    def save(self, item: StrictQuarantineAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictQuarantineAudit]: ...


@dataclass
class MemoryStrictQuarantineAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictQuarantineAudit]
    order: list[str]

    def find(self, code: str) -> StrictQuarantineAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictQuarantineAudit) -> None:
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

    def list(self) -> list[StrictQuarantineAudit]:
        out: list[StrictQuarantineAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_quarantine_audit_store() -> StrictQuarantineAuditStore:
    return MemoryStrictQuarantineAuditStore(items={}, order=[])


@dataclass
class CachedStrictQuarantineAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictQuarantineAuditStore
    entries: dict[str, StrictQuarantineAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictQuarantineAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictQuarantineAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictQuarantineAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictQuarantineAudit]:
        return self.inner.list()


def new_cached_strict_quarantine_audit_store(
    inner: MemoryStrictQuarantineAuditStore,
    ttl: int,
    clock: Clock,
) -> StrictQuarantineAuditStore:
    return CachedStrictQuarantineAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictQuarantineAuditQuery:
    """Selects strict quarantine audits. Empty fields match all."""

    category: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictQuarantineAudit) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictQuarantineAudit]) -> list[StrictQuarantineAudit]:
        matched: list[StrictQuarantineAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_quarantine_audits(
    store: StrictQuarantineAuditStore,
    query: StrictQuarantineAuditQuery,
) -> list[StrictQuarantineAudit]:
    return query.apply(store.list())


@dataclass
class StrictQuarantineAuditReport:
    """Totals of strict quarantine audits by category."""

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


def build_strict_quarantine_audit_report(
    title: str,
    items: list[StrictQuarantineAudit],
    clock: Clock,
) -> StrictQuarantineAuditReport:
    groups: dict[str, list[StrictQuarantineAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictQuarantineAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return StrictQuarantineAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictQuarantineAuditDesk:
    """Moves strict quarantine audits through their life cycle and keeps a journal of what it did."""

    store: StrictQuarantineAuditStore
    validator: StrictQuarantineAuditValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict quarantine audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictQuarantineAuditStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict quarantine audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictQuarantineAuditStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_strict_quarantine_audit_desk(store: StrictQuarantineAuditStore, clock: Clock) -> StrictQuarantineAuditDesk:
    return StrictQuarantineAuditDesk(
        store=store,
        validator=default_strict_quarantine_audit_validator(),
        clock=clock,
        journal=[],
    )


def strict_quarantine_audit_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_strict_quarantine_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-quarantine-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_quarantine_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def classify_strict_quarantine_audit(score: float) -> str:
    """Names the band a strict quarantine audit score falls in."""
    if score < 6.8:
        return "watch"
    if score < 6.9:
        return "minimal"
    if score < 100.0:
        return "high"
    return "critical"
