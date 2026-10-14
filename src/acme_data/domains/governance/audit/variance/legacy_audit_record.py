"""Legacy audit records: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyAuditRecordStatus(StrEnum):
    """Where a legacy audit record is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyAuditRecord:
    """One legacy audit record, with what the planners need to act on it."""

    code: str
    title: str
    locale: str
    ratio: float
    approved: bool
    batch_size: int
    owner_team: str
    attempts: int
    status: LegacyAuditRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyAuditRecordStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyAuditRecordStatus) -> bool:
        match self.status:
            case LegacyAuditRecordStatus.IDLE:
                match next_:
                    case LegacyAuditRecordStatus.DRAINING:
                        return True
                return False
            case LegacyAuditRecordStatus.WARMING:
                match next_:
                    case LegacyAuditRecordStatus.DRAINING:
                        return True
                return False
            case LegacyAuditRecordStatus.READY:
                match next_:
                    case LegacyAuditRecordStatus.STOPPED:
                        return True
                return False
            case LegacyAuditRecordStatus.DRAINING:
                match next_:
                    case LegacyAuditRecordStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyAuditRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy audit record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_total(self) -> float:
        return round(float(self.batch_size) + float(self.attempts), 2)

    def copy(self) -> LegacyAuditRecord:
        return LegacyAuditRecord(
            code=self.code,
            title=self.title,
            locale=self.locale,
            ratio=self.ratio,
            approved=self.approved,
            batch_size=self.batch_size,
            owner_team=self.owner_team,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_legacy_audit_record(code: str, title: str) -> LegacyAuditRecord:
    """Starts a legacy audit record in status idle."""
    return LegacyAuditRecord(
        code=code,
        title=title,
        locale="",
        ratio=0.0,
        approved=False,
        batch_size=0,
        owner_team="",
        attempts=0,
        status=LegacyAuditRecordStatus.IDLE,
    )


class LegacyAuditRecordRule(Protocol):
    """A rule a legacy audit record must pass. Check returns its problems, or none."""

    def check(self, item: LegacyAuditRecord) -> list[str]: ...


@dataclass
class LegacyAuditRecordBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: LegacyAuditRecord) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class LegacyAuditRecordRequiredLocaleRule:
    message: str

    def check(self, item: LegacyAuditRecord) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyAuditRecordRatioRangeRule:
    min: float
    max: float

    def check(self, item: LegacyAuditRecord) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class LegacyAuditRecordAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: LegacyAuditRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is too long"]
        return []


@dataclass
class LegacyAuditRecordCodeLengthRule:
    max_length: int

    def check(self, item: LegacyAuditRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyAuditRecordValidator:
    """Runs every rule of a legacy audit record."""

    rules: list[LegacyAuditRecordRule]

    def validate(self, item: LegacyAuditRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyAuditRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyAuditRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_audit_record_validator() -> LegacyAuditRecordValidator:
    return LegacyAuditRecordValidator(
        rules=[LegacyAuditRecordBatchSizeRangeRule(min=32, max=120), LegacyAuditRecordRequiredLocaleRule(message="legacy audit record needs an entry"), LegacyAuditRecordRatioRangeRule(min=5.6, max=89.4), LegacyAuditRecordAllowedOwnerTeamRule(allowed=[]), LegacyAuditRecordCodeLengthRule(max_length=64)],
    )


class LegacyAuditRecordStore(Protocol):
    """Keeps legacy audit records by code."""

    def find(self, code: str) -> LegacyAuditRecord | None: ...

    def save(self, item: LegacyAuditRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyAuditRecord]: ...


@dataclass
class MemoryLegacyAuditRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyAuditRecord]
    order: list[str]

    def find(self, code: str) -> LegacyAuditRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyAuditRecord) -> None:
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

    def list(self) -> list[LegacyAuditRecord]:
        out: list[LegacyAuditRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_audit_record_store() -> LegacyAuditRecordStore:
    return MemoryLegacyAuditRecordStore(items={}, order=[])


@dataclass
class CachedLegacyAuditRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyAuditRecordStore
    entries: dict[str, LegacyAuditRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyAuditRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyAuditRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyAuditRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyAuditRecord]:
        return self.inner.list()


def new_cached_legacy_audit_record_store(
    inner: MemoryLegacyAuditRecordStore,
    ttl: int,
    clock: Clock,
) -> LegacyAuditRecordStore:
    return CachedLegacyAuditRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class LegacyAuditRecordQuery:
    """Selects legacy audit records. Empty fields match all."""

    locale: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyAuditRecord) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyAuditRecord]) -> list[LegacyAuditRecord]:
        matched: list[LegacyAuditRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_audit_records(
    store: LegacyAuditRecordStore,
    query: LegacyAuditRecordQuery,
) -> list[LegacyAuditRecord]:
    return query.apply(store.list())


@dataclass
class LegacyAuditRecordView:
    """How screens and exports show a legacy audit record."""

    code: str
    title: str
    locale: str
    ratio: str
    approved: str
    batch_size: str
    owner_team_text: str
    attempts_text: str
    status_label: str


def to_legacy_audit_record_view(item: LegacyAuditRecord) -> LegacyAuditRecordView:
    return LegacyAuditRecordView(
        code=item.code,
        title=truncate(item.title, 40),
        locale=truncate(item.locale, 64),
        ratio=format(item.ratio, ".2f"),
        approved=f"{item.approved}",
        batch_size=str(item.batch_size),
        owner_team_text=item.owner_team,
        attempts_text=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_audit_record_views(items: list[LegacyAuditRecord]) -> list[LegacyAuditRecordView]:
    views: list[LegacyAuditRecordView] = []
    for item in items:
        views.append(to_legacy_audit_record_view(item))
    return views


def sum_legacy_audit_record_view(view: LegacyAuditRecordView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_batch_size = int(view.batch_size)
    parsed_attempts = int(view.attempts_text)
    return parsed_ratio + float(parsed_batch_size) + float(parsed_attempts)


@dataclass
class LegacyAuditRecordReport:
    """Totals of legacy audit records by locale."""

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


def build_legacy_audit_record_report(
    title: str,
    items: list[LegacyAuditRecord],
    clock: Clock,
) -> LegacyAuditRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return LegacyAuditRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyAuditRecordCoordinator:
    """Moves legacy audit records through their life cycle and keeps a journal of what it did."""

    store: LegacyAuditRecordStore
    validator: LegacyAuditRecordValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy audit record {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyAuditRecordStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy audit record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyAuditRecordStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_legacy_audit_record_coordinator(
    store: LegacyAuditRecordStore,
    clock: Clock,
) -> LegacyAuditRecordCoordinator:
    return LegacyAuditRecordCoordinator(
        store=store,
        validator=default_legacy_audit_record_validator(),
        clock=clock,
        journal=[],
    )


def probe_legacy_audit_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-audit-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_audit_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 14498.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 14498.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_legacy_audit_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_audit_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
