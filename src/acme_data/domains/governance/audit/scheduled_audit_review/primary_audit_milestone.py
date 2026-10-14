"""Primary audit milestones: the record, its validation rules, stores, views, reports, workflow, and policies."""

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


class PrimaryAuditMilestoneStatus(StrEnum):
    """Where a primary audit milestone is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryAuditMilestone:
    """A primary audit milestone. Its code is unique within a tenant."""

    code: str
    label: str
    watermark: int
    discount: float
    locale: str
    notes: str
    segment: str
    sequence: int
    job_id: str
    status: PrimaryAuditMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryAuditMilestoneStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryAuditMilestoneStatus) -> bool:
        match self.status:
            case PrimaryAuditMilestoneStatus.PROPOSED:
                return next_ == PrimaryAuditMilestoneStatus.WITHDRAWN
            case PrimaryAuditMilestoneStatus.APPROVED:
                match next_:
                    case PrimaryAuditMilestoneStatus.WITHDRAWN:
                        return True
                return False
            case PrimaryAuditMilestoneStatus.REJECTED:
                return next_ == PrimaryAuditMilestoneStatus.WITHDRAWN
        return False

    def move_to(self, next_: PrimaryAuditMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary audit milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_total(self) -> float:
        return round(float(self.sequence) + self.discount, 2)

    def copy(self) -> PrimaryAuditMilestone:
        return PrimaryAuditMilestone(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            discount=self.discount,
            locale=self.locale,
            notes=self.notes,
            segment=self.segment,
            sequence=self.sequence,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_primary_audit_milestone(code: str, label: str) -> PrimaryAuditMilestone:
    """Starts a primary audit milestone in status proposed."""
    return PrimaryAuditMilestone(
        code=code,
        label=label,
        watermark=0,
        discount=0.0,
        locale="",
        notes="",
        segment="",
        sequence=0,
        job_id="",
        status=PrimaryAuditMilestoneStatus.PROPOSED,
    )


class PrimaryAuditMilestoneRule(Protocol):
    """A rule a primary audit milestone must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryAuditMilestone) -> list[str]: ...


@dataclass
class PrimaryAuditMilestoneRequiredNotesRule:
    message: str

    def check(self, item: PrimaryAuditMilestone) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryAuditMilestoneRequiredCodeRule:
    message: str

    def check(self, item: PrimaryAuditMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryAuditMilestoneRequiredLabelRule:
    message: str

    def check(self, item: PrimaryAuditMilestone) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryAuditMilestoneLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryAuditMilestone) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryAuditMilestoneValidator:
    """Runs every rule of a primary audit milestone."""

    rules: list[PrimaryAuditMilestoneRule]

    def validate(self, item: PrimaryAuditMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryAuditMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryAuditMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_audit_milestone_validator() -> PrimaryAuditMilestoneValidator:
    return PrimaryAuditMilestoneValidator(
        rules=[PrimaryAuditMilestoneRequiredNotesRule(message="primary audit milestone needs this field"), PrimaryAuditMilestoneRequiredCodeRule(message="primary audit milestone needs a value"), PrimaryAuditMilestoneRequiredLabelRule(message="primary audit milestone needs a value"), PrimaryAuditMilestoneLabelLengthRule(max_length=80)],
    )


class PrimaryAuditMilestoneStore(Protocol):
    """Keeps primary audit milestones by code."""

    def find(self, code: str) -> PrimaryAuditMilestone | None: ...

    def save(self, item: PrimaryAuditMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryAuditMilestone]: ...


@dataclass
class MemoryPrimaryAuditMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryAuditMilestone]
    order: list[str]

    def find(self, code: str) -> PrimaryAuditMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryAuditMilestone) -> None:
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

    def list(self) -> list[PrimaryAuditMilestone]:
        out: list[PrimaryAuditMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_audit_milestone_store() -> PrimaryAuditMilestoneStore:
    return MemoryPrimaryAuditMilestoneStore(items={}, order=[])


@dataclass
class CachedPrimaryAuditMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryAuditMilestoneStore
    entries: dict[str, PrimaryAuditMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryAuditMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryAuditMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryAuditMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryAuditMilestone]:
        return self.inner.list()


def new_cached_primary_audit_milestone_store(
    inner: MemoryPrimaryAuditMilestoneStore,
    ttl: int,
    clock: Clock,
) -> PrimaryAuditMilestoneStore:
    return CachedPrimaryAuditMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryAuditMilestoneQuery:
    """Selects primary audit milestones. Empty fields match all."""

    locale: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryAuditMilestone) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryAuditMilestone]) -> list[PrimaryAuditMilestone]:
        matched: list[PrimaryAuditMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_audit_milestones(
    store: PrimaryAuditMilestoneStore,
    query: PrimaryAuditMilestoneQuery,
) -> list[PrimaryAuditMilestone]:
    return query.apply(store.list())


@dataclass
class PrimaryAuditMilestoneView:
    """How screens and exports show a primary audit milestone."""

    code: str
    label_text: str
    watermark: str
    discount: str
    locale: str
    notes: str
    segment: str
    sequence: str
    job_id: str
    status_label: str


def to_primary_audit_milestone_view(item: PrimaryAuditMilestone) -> PrimaryAuditMilestoneView:
    return PrimaryAuditMilestoneView(
        code=truncate(item.code, 40),
        label_text=item.label,
        watermark=str(item.watermark),
        discount=format(item.discount, ".2f"),
        locale=item.locale,
        notes=item.notes,
        segment=truncate(item.segment, 64),
        sequence=str(item.sequence),
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_primary_audit_milestone_views(items: list[PrimaryAuditMilestone]) -> list[PrimaryAuditMilestoneView]:
    views: list[PrimaryAuditMilestoneView] = []
    for item in items:
        views.append(to_primary_audit_milestone_view(item))
    return views


def sum_primary_audit_milestone_view(view: PrimaryAuditMilestoneView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_discount = float(view.discount)
    parsed_sequence = int(view.sequence)
    return float(parsed_watermark) + parsed_discount + float(parsed_sequence)


@dataclass
class PrimaryAuditMilestoneReport:
    """Totals of primary audit milestones by locale."""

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


def build_primary_audit_milestone_report(
    title: str,
    items: list[PrimaryAuditMilestone],
    clock: Clock,
) -> PrimaryAuditMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryAuditMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryAuditMilestoneWorkflow:
    """Moves primary audit milestones through their life cycle and keeps a journal of what it did."""

    store: PrimaryAuditMilestoneStore
    validator: PrimaryAuditMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary audit milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryAuditMilestoneStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary audit milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryAuditMilestoneStatus.WITHDRAWN)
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


def new_primary_audit_milestone_workflow(
    store: PrimaryAuditMilestoneStore,
    clock: Clock,
) -> PrimaryAuditMilestoneWorkflow:
    return PrimaryAuditMilestoneWorkflow(
        store=store,
        validator=default_primary_audit_milestone_validator(),
        clock=clock,
        journal=[],
    )


def normalize_primary_audit_milestone_code(code: str) -> str:
    """Puts a primary audit milestone code in its canonical PAM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PAM-"):
        return clean
    return f"PAM-{clean.replace(' ', '-')}"


def probe_primary_audit_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-audit-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_primary_audit_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
