"""Strict sync run audits: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.mapping_quota.global_mapping_quota import GlobalMappingQuota
from acme_data.domains.ingestion.mapping.mapping_quota.mapping_preference import normalize_mapping_preference_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictSyncRunAuditStatus(StrEnum):
    """Where a strict sync run audit is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictSyncRunAudit:
    """The record of a strict sync run audit and its current status."""

    code: str
    name: str
    window_days: int
    notes: str
    contact_email: str
    maximum: float
    batch_size: int
    attributes: dict[str, str]
    threshold: float
    status: StrictSyncRunAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictSyncRunAuditStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictSyncRunAuditStatus) -> bool:
        match self.status:
            case StrictSyncRunAuditStatus.OPEN:
                match next_:
                    case StrictSyncRunAuditStatus.IN_REVIEW | StrictSyncRunAuditStatus.REOPENED:
                        return True
                return False
            case StrictSyncRunAuditStatus.IN_REVIEW:
                match next_:
                    case StrictSyncRunAuditStatus.REOPENED | StrictSyncRunAuditStatus.ARCHIVED:
                        return True
                return False
            case StrictSyncRunAuditStatus.RESOLVED:
                match next_:
                    case StrictSyncRunAuditStatus.REOPENED:
                        return True
                return False
            case StrictSyncRunAuditStatus.REOPENED:
                match next_:
                    case StrictSyncRunAuditStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictSyncRunAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict sync run audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_value(self) -> float:
        return round(float(self.window_days) * self.maximum, 2)

    def copy(self) -> StrictSyncRunAudit:
        return StrictSyncRunAudit(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            notes=self.notes,
            contact_email=self.contact_email,
            maximum=self.maximum,
            batch_size=self.batch_size,
            attributes=self.attributes,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_sync_run_audit(code: str, name: str) -> StrictSyncRunAudit:
    """Starts a strict sync run audit in status open."""
    return StrictSyncRunAudit(
        code=code,
        name=name,
        window_days=0,
        notes="",
        contact_email="",
        maximum=0.0,
        batch_size=0,
        attributes={},
        threshold=0.0,
        status=StrictSyncRunAuditStatus.OPEN,
    )


class StrictSyncRunAuditRule(Protocol):
    """A rule a strict sync run audit must pass. Check returns its problems, or none."""

    def check(self, item: StrictSyncRunAudit) -> list[str]: ...


@dataclass
class StrictSyncRunAuditThresholdRangeRule:
    min: float
    max: float

    def check(self, item: StrictSyncRunAudit) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictSyncRunAuditRequiredCodeRule:
    message: str

    def check(self, item: StrictSyncRunAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictSyncRunAuditContactEmailLengthRule:
    max_length: int

    def check(self, item: StrictSyncRunAudit) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictSyncRunAuditValidator:
    """Runs every rule of a strict sync run audit."""

    rules: list[StrictSyncRunAuditRule]

    def validate(self, item: StrictSyncRunAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictSyncRunAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictSyncRunAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_sync_run_audit_validator() -> StrictSyncRunAuditValidator:
    return StrictSyncRunAuditValidator(
        rules=[StrictSyncRunAuditThresholdRangeRule(min=7.3, max=2539.4), StrictSyncRunAuditRequiredCodeRule(message="strict sync run audit needs this field"), StrictSyncRunAuditContactEmailLengthRule(max_length=64)],
    )


class StrictSyncRunAuditStore(Protocol):
    """Keeps strict sync run audits by code."""

    def find(self, code: str) -> StrictSyncRunAudit | None: ...

    def save(self, item: StrictSyncRunAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictSyncRunAudit]: ...


@dataclass
class MemoryStrictSyncRunAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictSyncRunAudit]
    order: list[str]

    def find(self, code: str) -> StrictSyncRunAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictSyncRunAudit) -> None:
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

    def list(self) -> list[StrictSyncRunAudit]:
        out: list[StrictSyncRunAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_sync_run_audit_store() -> StrictSyncRunAuditStore:
    return MemoryStrictSyncRunAuditStore(items={}, order=[])


@dataclass
class CachedStrictSyncRunAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictSyncRunAuditStore
    entries: dict[str, StrictSyncRunAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictSyncRunAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictSyncRunAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictSyncRunAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictSyncRunAudit]:
        return self.inner.list()


def new_cached_strict_sync_run_audit_store(
    inner: MemoryStrictSyncRunAuditStore,
    ttl: int,
    clock: Clock,
) -> StrictSyncRunAuditStore:
    return CachedStrictSyncRunAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictSyncRunAuditQuery:
    """Selects strict sync run audits. Empty fields match all."""

    name: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictSyncRunAudit) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictSyncRunAudit]) -> list[StrictSyncRunAudit]:
        matched: list[StrictSyncRunAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_sync_run_audits(
    store: StrictSyncRunAuditStore,
    query: StrictSyncRunAuditQuery,
) -> list[StrictSyncRunAudit]:
    return query.apply(store.list())


@dataclass
class StrictSyncRunAuditView:
    """How screens and exports show a strict sync run audit."""

    code_text: str
    name_text: str
    window_days_text: str
    notes: str
    contact_email: str
    maximum: str
    batch_size: str
    threshold_text: str
    status_label: str


def to_strict_sync_run_audit_view(item: StrictSyncRunAudit) -> StrictSyncRunAuditView:
    return StrictSyncRunAuditView(
        code_text=truncate(item.code, 64),
        name_text=item.name,
        window_days_text=str(item.window_days),
        notes=truncate(item.notes, 120),
        contact_email=item.contact_email,
        maximum=format(item.maximum, ".2f"),
        batch_size=str(item.batch_size),
        threshold_text=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_sync_run_audit_views(items: list[StrictSyncRunAudit]) -> list[StrictSyncRunAuditView]:
    views: list[StrictSyncRunAuditView] = []
    for item in items:
        views.append(to_strict_sync_run_audit_view(item))
    return views


def sum_strict_sync_run_audit_view(view: StrictSyncRunAuditView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_maximum = float(view.maximum)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_window_days) + parsed_maximum + float(parsed_batch_size)


@dataclass
class StrictSyncRunAuditReport:
    """Totals of strict sync run audits by name."""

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


def build_strict_sync_run_audit_report(
    title: str,
    items: list[StrictSyncRunAudit],
    clock: Clock,
) -> StrictSyncRunAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictSyncRunAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictSyncRunAuditService:
    """Moves strict sync run audits through their life cycle and keeps a journal of what it did."""

    store: StrictSyncRunAuditStore
    validator: StrictSyncRunAuditValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict sync run audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictSyncRunAuditStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict sync run audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictSyncRunAuditStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_strict_sync_run_audit_service(store: StrictSyncRunAuditStore, clock: Clock) -> StrictSyncRunAuditService:
    return StrictSyncRunAuditService(
        store=store,
        validator=default_strict_sync_run_audit_validator(),
        clock=clock,
        journal=[],
    )


def strict_sync_run_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_strict_sync_run_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-sync-run-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_strict_sync_run_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_strict_sync_run_audit(score: float) -> str:
    """Names the band a strict sync run audit score falls in."""
    if score < 42.2:
        return "high"
    if score < 71.4:
        return "elevated"
    if score < 85.2:
        return "watch"
    if score < 92.6:
        return "ok"
    return "low"


def summarize_global_mapping_quotas_for_audit(items: list[GlobalMappingQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_strict_sync_run_audits_from_quota(items: list[GlobalMappingQuota]) -> list[StrictSyncRunAudit]:
    out: list[StrictSyncRunAudit] = []
    for item in items:
        derived = new_strict_sync_run_audit(item.code + "-draft", item.label())
        out.append(derived)
    return out


def estimate_strict_sync_run_audit(item: StrictSyncRunAudit) -> str:
    return normalize_mapping_preference_code(item.code)
