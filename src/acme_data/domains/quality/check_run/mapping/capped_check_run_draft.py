"""Capped check run drafts: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.estimate.lenient_incident_schedule import (
    LenientIncidentSchedule,
    classify_lenient_incident_schedule,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedCheckRunDraftStatus(StrEnum):
    """Where a capped check run draft is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedCheckRunDraft:
    """A capped check run draft as the check run team keeps it."""

    code: str
    name: str
    notes: str
    title: str
    active: bool
    drift: float
    owner_id: str
    batch_size: int
    pinned: bool
    amount: float
    status: CappedCheckRunDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCheckRunDraftStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedCheckRunDraftStatus) -> bool:
        match self.status:
            case CappedCheckRunDraftStatus.REQUESTED:
                match next_:
                    case CappedCheckRunDraftStatus.GRANTED:
                        return True
                return False
            case CappedCheckRunDraftStatus.GRANTED:
                return next_ == CappedCheckRunDraftStatus.REVOKED
            case CappedCheckRunDraftStatus.REVOKED:
                return next_ == CappedCheckRunDraftStatus.EXPIRED
        return False

    def move_to(self, next_: CappedCheckRunDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped check run draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped check run draft'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.amount + float(self.batch_size), 2)

    def copy(self) -> CappedCheckRunDraft:
        return CappedCheckRunDraft(
            code=self.code,
            name=self.name,
            notes=self.notes,
            title=self.title,
            active=self.active,
            drift=self.drift,
            owner_id=self.owner_id,
            batch_size=self.batch_size,
            pinned=self.pinned,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_check_run_draft(code: str, name: str) -> CappedCheckRunDraft:
    """Starts a capped check run draft in status requested."""
    return CappedCheckRunDraft(
        code=code,
        name=name,
        notes="",
        title="",
        active=False,
        drift=0.0,
        owner_id="",
        batch_size=0,
        pinned=False,
        amount=0.0,
        status=CappedCheckRunDraftStatus.REQUESTED,
    )


class CappedCheckRunDraftRule(Protocol):
    """A rule a capped check run draft must pass. Check returns its problems, or none."""

    def check(self, item: CappedCheckRunDraft) -> list[str]: ...


@dataclass
class CappedCheckRunDraftNotesLengthRule:
    max_length: int

    def check(self, item: CappedCheckRunDraft) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCheckRunDraftActiveGuardRule:
    limit: float

    def check(self, item: CappedCheckRunDraft) -> list[str]:
        if item.active and item.drift > self.limit:
            return [f"drift {item.drift} exceeds {self.limit} while active"]
        return []


@dataclass
class CappedCheckRunDraftAmountRangeRule:
    min: float
    max: float

    def check(self, item: CappedCheckRunDraft) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class CappedCheckRunDraftTitleLengthRule:
    max_length: int

    def check(self, item: CappedCheckRunDraft) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCheckRunDraftRequiredNotesRule:
    message: str

    def check(self, item: CappedCheckRunDraft) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCheckRunDraftNameLengthRule:
    max_length: int

    def check(self, item: CappedCheckRunDraft) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCheckRunDraftValidator:
    """Runs every rule of a capped check run draft."""

    rules: list[CappedCheckRunDraftRule]

    def validate(self, item: CappedCheckRunDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedCheckRunDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCheckRunDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_check_run_draft_validator() -> CappedCheckRunDraftValidator:
    return CappedCheckRunDraftValidator(
        rules=[CappedCheckRunDraftNotesLengthRule(max_length=86400), CappedCheckRunDraftActiveGuardRule(limit=3.2), CappedCheckRunDraftAmountRangeRule(min=7.1, max=2340.4), CappedCheckRunDraftTitleLengthRule(max_length=64), CappedCheckRunDraftRequiredNotesRule(message="capped check run draft needs this field"), CappedCheckRunDraftNameLengthRule(max_length=3600)],
    )


@dataclass
class CappedCheckRunDraftView:
    """How screens and exports show a capped check run draft."""

    code: str
    name_text: str
    notes: str
    title: str
    active_text: str
    drift: str
    owner_id: str
    batch_size_text: str
    pinned: str
    amount_text: str
    status_label: str


def to_capped_check_run_draft_view(item: CappedCheckRunDraft) -> CappedCheckRunDraftView:
    return CappedCheckRunDraftView(
        code=item.code,
        name_text=item.name,
        notes=truncate(item.notes, 40),
        title=item.title,
        active_text=f"{item.active}",
        drift=format(item.drift, ".2f"),
        owner_id=truncate(item.owner_id, 80),
        batch_size_text=str(item.batch_size),
        pinned=f"{item.pinned}",
        amount_text=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_check_run_draft_views(items: list[CappedCheckRunDraft]) -> list[CappedCheckRunDraftView]:
    views: list[CappedCheckRunDraftView] = []
    for item in items:
        views.append(to_capped_check_run_draft_view(item))
    return views


def sum_capped_check_run_draft_view(view: CappedCheckRunDraftView) -> float:
    parsed_drift = float(view.drift)
    parsed_batch_size = int(view.batch_size_text)
    parsed_amount = float(view.amount_text)
    return parsed_drift + float(parsed_batch_size) + parsed_amount


@dataclass
class CappedCheckRunDraftReport:
    """Totals of capped check run drafts by name."""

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


def build_capped_check_run_draft_report(
    title: str,
    items: list[CappedCheckRunDraft],
    clock: Clock,
) -> CappedCheckRunDraftReport:
    groups: dict[str, list[CappedCheckRunDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedCheckRunDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return CappedCheckRunDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_check_run_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_capped_check_run_draft_code(code: str) -> str:
    """Puts a capped check run draft code in its canonical CCRD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CCRD-"):
        return clean
    return f"CCRD-{clean.replace(' ', '-')}"


def probe_capped_check_run_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-check-run-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_check_run_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74297.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74297.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_lenient_incident_schedules_for_draft(items: list[LenientIncidentSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_capped_check_run_drafts_from_schedule(items: list[LenientIncidentSchedule]) -> list[CappedCheckRunDraft]:
    out: list[CappedCheckRunDraft] = []
    for item in items:
        derived = new_capped_check_run_draft(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_capped_check_run_draft(item: CappedCheckRunDraft) -> str:
    return classify_lenient_incident_schedule(item.weighted_exposure())
