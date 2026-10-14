"""Rolling domain audits: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.classification_claim.classification_segment import (
    ClassificationSegment,
)
from acme_data.domains.catalogops.classification.classification_claim.default_classification_claim import (
    classify_default_classification_claim,
)
from acme_data.domains.catalogops.domain.metric.domain_metric import DomainMetric
from acme_data.domains.catalogops.domain.metric.rolling_domain_rollup import classify_rolling_domain_rollup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingDomainAuditStatus(StrEnum):
    """Where a rolling domain audit is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollingDomainAudit:
    """The record of a rolling domain audit and its current status."""

    code: str
    title: str
    name: str
    external_ref: str
    source: str
    quantity: int
    status: RollingDomainAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingDomainAuditStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollingDomainAuditStatus) -> bool:
        match self.status:
            case RollingDomainAuditStatus.IDLE:
                return next_ == RollingDomainAuditStatus.DRAINING
            case RollingDomainAuditStatus.WARMING:
                return next_ == RollingDomainAuditStatus.DRAINING
            case RollingDomainAuditStatus.READY:
                return next_ == RollingDomainAuditStatus.DRAINING or next_ == RollingDomainAuditStatus.STOPPED
            case RollingDomainAuditStatus.DRAINING:
                match next_:
                    case RollingDomainAuditStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingDomainAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling domain audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling domain audit'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> RollingDomainAudit:
        return RollingDomainAudit(
            code=self.code,
            title=self.title,
            name=self.name,
            external_ref=self.external_ref,
            source=self.source,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_rolling_domain_audit(code: str, title: str) -> RollingDomainAudit:
    """Starts a rolling domain audit in status idle."""
    return RollingDomainAudit(
        code=code,
        title=title,
        name="",
        external_ref="",
        source="",
        quantity=0,
        status=RollingDomainAuditStatus.IDLE,
    )


class RollingDomainAuditRule(Protocol):
    """A rule a rolling domain audit must pass. Check returns its problems, or none."""

    def check(self, item: RollingDomainAudit) -> list[str]: ...


@dataclass
class RollingDomainAuditCodeLengthRule:
    max_length: int

    def check(self, item: RollingDomainAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingDomainAuditTitleLengthRule:
    max_length: int

    def check(self, item: RollingDomainAudit) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingDomainAuditRequiredExternalRefRule:
    message: str

    def check(self, item: RollingDomainAudit) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingDomainAuditAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: RollingDomainAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is too long"]
        return []


@dataclass
class RollingDomainAuditRequiredTitleRule:
    message: str

    def check(self, item: RollingDomainAudit) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingDomainAuditValidator:
    """Runs every rule of a rolling domain audit."""

    rules: list[RollingDomainAuditRule]

    def validate(self, item: RollingDomainAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingDomainAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingDomainAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_domain_audit_validator() -> RollingDomainAuditValidator:
    return RollingDomainAuditValidator(
        rules=[RollingDomainAuditCodeLengthRule(max_length=3600), RollingDomainAuditTitleLengthRule(max_length=86400), RollingDomainAuditRequiredExternalRefRule(message="rolling domain audit needs an entry"), RollingDomainAuditAllowedExternalRefRule(allowed=[]), RollingDomainAuditRequiredTitleRule(message="rolling domain audit needs an entry")],
    )


class RollingDomainAuditStore(Protocol):
    """Keeps rolling domain audits by code."""

    def find(self, code: str) -> RollingDomainAudit | None: ...

    def save(self, item: RollingDomainAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingDomainAudit]: ...


@dataclass
class MemoryRollingDomainAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingDomainAudit]
    order: list[str]

    def find(self, code: str) -> RollingDomainAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingDomainAudit) -> None:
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

    def list(self) -> list[RollingDomainAudit]:
        out: list[RollingDomainAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_domain_audit_store() -> RollingDomainAuditStore:
    return MemoryRollingDomainAuditStore(items={}, order=[])


@dataclass
class CachedRollingDomainAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingDomainAuditStore
    entries: dict[str, RollingDomainAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingDomainAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingDomainAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingDomainAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingDomainAudit]:
        return self.inner.list()


def new_cached_rolling_domain_audit_store(
    inner: MemoryRollingDomainAuditStore,
    ttl: int,
    clock: Clock,
) -> RollingDomainAuditStore:
    return CachedRollingDomainAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingDomainAuditQuery:
    """Selects rolling domain audits. Empty fields match all."""

    source: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingDomainAudit) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingDomainAudit]) -> list[RollingDomainAudit]:
        matched: list[RollingDomainAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_domain_audits(
    store: RollingDomainAuditStore,
    query: RollingDomainAuditQuery,
) -> list[RollingDomainAudit]:
    return query.apply(store.list())


@dataclass
class RollingDomainAuditView:
    """How screens and exports show a rolling domain audit."""

    code: str
    title: str
    name: str
    external_ref: str
    source: str
    quantity: str
    status_label: str


def to_rolling_domain_audit_view(item: RollingDomainAudit) -> RollingDomainAuditView:
    return RollingDomainAuditView(
        code=item.code,
        title=item.title,
        name=item.name,
        external_ref=item.external_ref,
        source=item.source,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_domain_audit_views(items: list[RollingDomainAudit]) -> list[RollingDomainAuditView]:
    views: list[RollingDomainAuditView] = []
    for item in items:
        views.append(to_rolling_domain_audit_view(item))
    return views


def sum_rolling_domain_audit_view(view: RollingDomainAuditView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


@dataclass
class RollingDomainAuditReport:
    """Totals of rolling domain audits by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_rolling_domain_audit_report(
    title: str,
    items: list[RollingDomainAudit],
    clock: Clock,
) -> RollingDomainAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return RollingDomainAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingDomainAuditDesk:
    """Moves rolling domain audits through their life cycle and keeps a journal of what it did."""

    store: RollingDomainAuditStore
    validator: RollingDomainAuditValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling domain audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingDomainAuditStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling domain audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingDomainAuditStatus.STOPPED)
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


def new_rolling_domain_audit_desk(store: RollingDomainAuditStore, clock: Clock) -> RollingDomainAuditDesk:
    return RollingDomainAuditDesk(
        store=store,
        validator=default_rolling_domain_audit_validator(),
        clock=clock,
        journal=[],
    )


def rolling_domain_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30856.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30856.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_rolling_domain_audit_code(code: str) -> str:
    """Puts a rolling domain audit code in its canonical RDA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RDA-"):
        return clean
    return f"RDA-{clean.replace(' ', '-')}"


def rolling_domain_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_rolling_domain_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_domain_metrics_for_audit(items: list[DomainMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_rolling_domain_audits_from_metric(items: list[DomainMetric]) -> list[RollingDomainAudit]:
    out: list[RollingDomainAudit] = []
    for item in items:
        derived = new_rolling_domain_audit(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_rolling_domain_audit(item: RollingDomainAudit) -> str:
    return classify_rolling_domain_rollup(item.measured_value())


def summarize_classification_segments_for_audit(items: list[ClassificationSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_rolling_domain_audits_from_segment(items: list[ClassificationSegment]) -> list[RollingDomainAudit]:
    out: list[RollingDomainAudit] = []
    for item in items:
        derived = new_rolling_domain_audit(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_rolling_domain_audit(item: RollingDomainAudit) -> str:
    return classify_default_classification_claim(item.measured_value())
