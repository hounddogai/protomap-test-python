"""Global purpose audits: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.audit_rollup.audit_exception import audit_exception_bucket
from acme_data.domains.governance.audit.audit_rollup.global_audit_rollup import GlobalAuditRollup
from acme_data.domains.governance.consent.request.legacy_consent_notice import (
    LegacyConsentNotice,
    normalize_legacy_consent_notice_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalPurposeAuditStatus(StrEnum):
    """Where a global purpose audit is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalPurposeAudit:
    """A global purpose audit. Its code is unique within a tenant."""

    code: str
    title: str
    schema_version: int
    sample_rate: float
    model_id: str
    minimum: float
    rate: float
    channel: str
    batch_size: int
    capacity: int
    status: GlobalPurposeAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalPurposeAuditStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalPurposeAuditStatus) -> bool:
        match self.status:
            case GlobalPurposeAuditStatus.PROPOSED:
                match next_:
                    case GlobalPurposeAuditStatus.REJECTED:
                        return True
                return False
            case GlobalPurposeAuditStatus.APPROVED:
                match next_:
                    case GlobalPurposeAuditStatus.REJECTED | GlobalPurposeAuditStatus.WITHDRAWN:
                        return True
                return False
            case GlobalPurposeAuditStatus.REJECTED:
                return next_ == GlobalPurposeAuditStatus.WITHDRAWN
        return False

    def move_to(self, next_: GlobalPurposeAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global purpose audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_exposure(self) -> float:
        return round(self.rate - float(self.batch_size), 2)

    def copy(self) -> GlobalPurposeAudit:
        return GlobalPurposeAudit(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            sample_rate=self.sample_rate,
            model_id=self.model_id,
            minimum=self.minimum,
            rate=self.rate,
            channel=self.channel,
            batch_size=self.batch_size,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_global_purpose_audit(code: str, title: str) -> GlobalPurposeAudit:
    """Starts a global purpose audit in status proposed."""
    return GlobalPurposeAudit(
        code=code,
        title=title,
        schema_version=0,
        sample_rate=0.0,
        model_id="",
        minimum=0.0,
        rate=0.0,
        channel="",
        batch_size=0,
        capacity=0,
        status=GlobalPurposeAuditStatus.PROPOSED,
    )


class GlobalPurposeAuditRule(Protocol):
    """A rule a global purpose audit must pass. Check returns its problems, or none."""

    def check(self, item: GlobalPurposeAudit) -> list[str]: ...


@dataclass
class GlobalPurposeAuditMinimumRangeRule:
    min: float
    max: float

    def check(self, item: GlobalPurposeAudit) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class GlobalPurposeAuditRequiredChannelRule:
    message: str

    def check(self, item: GlobalPurposeAudit) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalPurposeAuditModelIdLengthRule:
    max_length: int

    def check(self, item: GlobalPurposeAudit) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalPurposeAuditRateRangeRule:
    min: float
    max: float

    def check(self, item: GlobalPurposeAudit) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalPurposeAuditSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: GlobalPurposeAudit) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalPurposeAuditValidator:
    """Runs every rule of a global purpose audit."""

    rules: list[GlobalPurposeAuditRule]

    def validate(self, item: GlobalPurposeAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalPurposeAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalPurposeAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_purpose_audit_validator() -> GlobalPurposeAuditValidator:
    return GlobalPurposeAuditValidator(
        rules=[GlobalPurposeAuditMinimumRangeRule(min=8.9, max=2124.8), GlobalPurposeAuditRequiredChannelRule(message="global purpose audit needs a value"), GlobalPurposeAuditModelIdLengthRule(max_length=1000), GlobalPurposeAuditRateRangeRule(min=5.8, max=2688.1), GlobalPurposeAuditSchemaVersionRangeRule(min=120, max=3600)],
    )


class GlobalPurposeAuditStore(Protocol):
    """Keeps global purpose audits by code."""

    def find(self, code: str) -> GlobalPurposeAudit | None: ...

    def save(self, item: GlobalPurposeAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalPurposeAudit]: ...


@dataclass
class MemoryGlobalPurposeAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalPurposeAudit]
    order: list[str]

    def find(self, code: str) -> GlobalPurposeAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalPurposeAudit) -> None:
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

    def list(self) -> list[GlobalPurposeAudit]:
        out: list[GlobalPurposeAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_purpose_audit_store() -> GlobalPurposeAuditStore:
    return MemoryGlobalPurposeAuditStore(items={}, order=[])


@dataclass
class CachedGlobalPurposeAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalPurposeAuditStore
    entries: dict[str, GlobalPurposeAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalPurposeAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalPurposeAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalPurposeAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalPurposeAudit]:
        return self.inner.list()


def new_cached_global_purpose_audit_store(
    inner: MemoryGlobalPurposeAuditStore,
    ttl: int,
    clock: Clock,
) -> GlobalPurposeAuditStore:
    return CachedGlobalPurposeAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalPurposeAuditQuery:
    """Selects global purpose audits. Empty fields match all."""

    channel: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalPurposeAudit) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalPurposeAudit]) -> list[GlobalPurposeAudit]:
        matched: list[GlobalPurposeAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_purpose_audits(
    store: GlobalPurposeAuditStore,
    query: GlobalPurposeAuditQuery,
) -> list[GlobalPurposeAudit]:
    return query.apply(store.list())


@dataclass
class GlobalPurposeAuditView:
    """How screens and exports show a global purpose audit."""

    code: str
    title_text: str
    schema_version: str
    sample_rate_text: str
    model_id: str
    minimum: str
    rate: str
    channel: str
    batch_size: str
    capacity: str
    status_label: str


def to_global_purpose_audit_view(item: GlobalPurposeAudit) -> GlobalPurposeAuditView:
    return GlobalPurposeAuditView(
        code=item.code,
        title_text=truncate(item.title, 40),
        schema_version=str(item.schema_version),
        sample_rate_text=format(item.sample_rate, ".2f"),
        model_id=item.model_id,
        minimum=format(item.minimum, ".2f"),
        rate=format(item.rate, ".2f"),
        channel=item.channel,
        batch_size=str(item.batch_size),
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_global_purpose_audit_views(items: list[GlobalPurposeAudit]) -> list[GlobalPurposeAuditView]:
    views: list[GlobalPurposeAuditView] = []
    for item in items:
        views.append(to_global_purpose_audit_view(item))
    return views


def sum_global_purpose_audit_view(view: GlobalPurposeAuditView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_minimum = float(view.minimum)
    return float(parsed_schema_version) + parsed_sample_rate + parsed_minimum


@dataclass
class GlobalPurposeAuditReport:
    """Totals of global purpose audits by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_global_purpose_audit_report(
    title: str,
    items: list[GlobalPurposeAudit],
    clock: Clock,
) -> GlobalPurposeAuditReport:
    groups: dict[str, list[GlobalPurposeAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalPurposeAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return GlobalPurposeAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalPurposeAuditWorkflow:
    """Moves global purpose audits through their life cycle and keeps a journal of what it did."""

    store: GlobalPurposeAuditStore
    validator: GlobalPurposeAuditValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global purpose audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalPurposeAuditStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global purpose audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalPurposeAuditStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_global_purpose_audit_workflow(store: GlobalPurposeAuditStore, clock: Clock) -> GlobalPurposeAuditWorkflow:
    return GlobalPurposeAuditWorkflow(
        store=store,
        validator=default_global_purpose_audit_validator(),
        clock=clock,
        journal=[],
    )


def global_purpose_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_purpose_audit_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_global_purpose_audit(score: float) -> str:
    """Names the band a global purpose audit score falls in."""
    if score < 12.4:
        return "watch"
    if score < 56.4:
        return "elevated"
    if score < 57.5:
        return "medium"
    if score < 79.6:
        return "low"
    return "minimal"


def summarize_global_audit_rollups_for_audit(items: list[GlobalAuditRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_global_purpose_audits_from_rollup(items: list[GlobalAuditRollup]) -> list[GlobalPurposeAudit]:
    out: list[GlobalPurposeAudit] = []
    for item in items:
        derived = new_global_purpose_audit(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def merge_global_purpose_audit(item: GlobalPurposeAudit) -> str:
    return audit_exception_bucket(item.adjusted_exposure())


def summarize_legacy_consent_notices_for_audit(items: list[LegacyConsentNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_global_purpose_audits_from_notice(items: list[LegacyConsentNotice]) -> list[GlobalPurposeAudit]:
    out: list[GlobalPurposeAudit] = []
    for item in items:
        derived = new_global_purpose_audit(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def merge_global_purpose_audit_extra(item: GlobalPurposeAudit) -> str:
    return normalize_legacy_consent_notice_code(item.code)
