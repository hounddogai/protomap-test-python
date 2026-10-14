"""Audit milestones: the record, its validation rules, stores, views, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.agreement.legacy_purpose_agreement import LegacyPurposeAgreement
from acme_data.domains.governance.purpose.agreement.seasonal_purpose_plan import classify_seasonal_purpose_plan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AuditMilestoneStatus(StrEnum):
    """Where a audit milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AuditMilestone:
    """One audit milestone, with what the planners need to act on it."""

    code: str
    title: str
    retries: int
    visible: bool
    sequence: int
    column: str
    sample_rate: float
    bytes_scanned: int
    status: AuditMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AuditMilestoneStatus) -> bool:
        match self.status:
            case AuditMilestoneStatus.PLANNED:
                match next_:
                    case AuditMilestoneStatus.IN_PROGRESS | AuditMilestoneStatus.CANCELLED:
                        return True
                return False
            case AuditMilestoneStatus.SCHEDULED:
                return next_ == AuditMilestoneStatus.IN_PROGRESS or next_ == AuditMilestoneStatus.COMPLETED
            case AuditMilestoneStatus.IN_PROGRESS:
                return next_ == AuditMilestoneStatus.COMPLETED or next_ == AuditMilestoneStatus.CANCELLED
            case AuditMilestoneStatus.COMPLETED:
                match next_:
                    case AuditMilestoneStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: AuditMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_exposure(self) -> float:
        return round(float(self.sequence) + self.sample_rate, 2)

    def copy(self) -> AuditMilestone:
        return AuditMilestone(
            code=self.code,
            title=self.title,
            retries=self.retries,
            visible=self.visible,
            sequence=self.sequence,
            column=self.column,
            sample_rate=self.sample_rate,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_audit_milestone(code: str, title: str) -> AuditMilestone:
    """Starts a audit milestone in status planned."""
    return AuditMilestone(
        code=code,
        title=title,
        retries=0,
        visible=False,
        sequence=0,
        column="",
        sample_rate=0.0,
        bytes_scanned=0,
        status=AuditMilestoneStatus.PLANNED,
    )


class AuditMilestoneRule(Protocol):
    """A rule a audit milestone must pass. Check returns its problems, or none."""

    def check(self, item: AuditMilestone) -> list[str]: ...


@dataclass
class AuditMilestoneSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: AuditMilestone) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class AuditMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: AuditMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AuditMilestoneRetriesRangeRule:
    min: int
    max: int

    def check(self, item: AuditMilestone) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class AuditMilestoneSequenceRangeRule:
    min: int
    max: int

    def check(self, item: AuditMilestone) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AuditMilestoneValidator:
    """Runs every rule of a audit milestone."""

    rules: list[AuditMilestoneRule]

    def validate(self, item: AuditMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AuditMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_milestone_validator() -> AuditMilestoneValidator:
    return AuditMilestoneValidator(
        rules=[AuditMilestoneSampleRateRangeRule(min=1.7, max=3701.4), AuditMilestoneCodePrefixRule(prefix="Q"), AuditMilestoneRetriesRangeRule(min=120, max=86400), AuditMilestoneSequenceRangeRule(min=80, max=3600)],
    )


class AuditMilestoneStore(Protocol):
    """Keeps audit milestones by code."""

    def find(self, code: str) -> AuditMilestone | None: ...

    def save(self, item: AuditMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditMilestone]: ...


@dataclass
class MemoryAuditMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditMilestone]
    order: list[str]

    def find(self, code: str) -> AuditMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditMilestone) -> None:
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

    def list(self) -> list[AuditMilestone]:
        out: list[AuditMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_milestone_store() -> AuditMilestoneStore:
    return MemoryAuditMilestoneStore(items={}, order=[])


@dataclass
class CachedAuditMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditMilestoneStore
    entries: dict[str, AuditMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditMilestone]:
        return self.inner.list()


def new_cached_audit_milestone_store(
    inner: MemoryAuditMilestoneStore,
    ttl: int,
    clock: Clock,
) -> AuditMilestoneStore:
    return CachedAuditMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditMilestoneQuery:
    """Selects audit milestones. Empty fields match all."""

    title: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: AuditMilestone) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditMilestone]) -> list[AuditMilestone]:
        matched: list[AuditMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_milestones(store: AuditMilestoneStore, query: AuditMilestoneQuery) -> list[AuditMilestone]:
    return query.apply(store.list())


@dataclass
class AuditMilestoneView:
    """How screens and exports show a audit milestone."""

    code: str
    title_text: str
    retries_text: str
    visible: str
    sequence: str
    column: str
    sample_rate: str
    bytes_scanned: str
    status_label: str


def to_audit_milestone_view(item: AuditMilestone) -> AuditMilestoneView:
    return AuditMilestoneView(
        code=item.code,
        title_text=item.title,
        retries_text=str(item.retries),
        visible=f"{item.visible}",
        sequence=str(item.sequence),
        column=item.column,
        sample_rate=format(item.sample_rate, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_audit_milestone_views(items: list[AuditMilestone]) -> list[AuditMilestoneView]:
    views: list[AuditMilestoneView] = []
    for item in items:
        views.append(to_audit_milestone_view(item))
    return views


def sum_audit_milestone_view(view: AuditMilestoneView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_sequence = int(view.sequence)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_retries) + float(parsed_sequence) + parsed_sample_rate


@dataclass
class AuditMilestoneReport:
    """Totals of audit milestones by title."""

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


def build_audit_milestone_report(title: str, items: list[AuditMilestone], clock: Clock) -> AuditMilestoneReport:
    groups: dict[str, list[AuditMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AuditMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return AuditMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AuditMilestoneManager:
    """Moves audit milestones through their life cycle and keeps a journal of what it did."""

    store: AuditMilestoneStore
    validator: AuditMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(AuditMilestoneStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AuditMilestoneStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_audit_milestone_manager(store: AuditMilestoneStore, clock: Clock) -> AuditMilestoneManager:
    return AuditMilestoneManager(
        store=store,
        validator=default_audit_milestone_validator(),
        clock=clock,
        journal=[],
    )


def normalize_audit_milestone_code(code: str) -> str:
    """Puts a audit milestone code in its canonical AM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AM-"):
        return clean
    return f"AM-{clean.replace(' ', '-')}"


def audit_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49277.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49277.0:
            break
        spent += amount
        accepted += 1
    return accepted


def audit_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_legacy_purpose_agreements_for_milestone(items: list[LegacyPurposeAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_audit_milestones_from_agreement(items: list[LegacyPurposeAgreement]) -> list[AuditMilestone]:
    out: list[AuditMilestone] = []
    for item in items:
        derived = new_audit_milestone(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def settle_audit_milestone(item: AuditMilestone) -> str:
    return classify_seasonal_purpose_plan(item.projected_exposure())
