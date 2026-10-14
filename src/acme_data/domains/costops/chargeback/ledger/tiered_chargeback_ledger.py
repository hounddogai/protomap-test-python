"""Tiered chargeback ledgers: the record, its validation rules, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.agreement.idle_cluster_request import (
    IdleClusterRequest,
    classify_idle_cluster_request,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize


class TieredChargebackLedgerStatus(StrEnum):
    """Where a tiered chargeback ledger is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredChargebackLedger:
    """A tiered chargeback ledger. Its code is unique within a tenant."""

    code: str
    title: str
    notes: str
    sequence: int
    retries: int
    contact_email: str
    status: TieredChargebackLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredChargebackLedgerStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredChargebackLedgerStatus) -> bool:
        match self.status:
            case TieredChargebackLedgerStatus.NEW:
                return next_ == TieredChargebackLedgerStatus.FAILED
            case TieredChargebackLedgerStatus.QUEUED:
                match next_:
                    case TieredChargebackLedgerStatus.DONE | TieredChargebackLedgerStatus.FAILED:
                        return True
                return False
            case TieredChargebackLedgerStatus.RUNNING:
                match next_:
                    case TieredChargebackLedgerStatus.DONE:
                        return True
                return False
            case TieredChargebackLedgerStatus.DONE:
                return next_ == TieredChargebackLedgerStatus.FAILED
        return False

    def move_to(self, next_: TieredChargebackLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered chargeback ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_exposure(self) -> float:
        return round(float(self.sequence) + float(self.retries), 2)

    def copy(self) -> TieredChargebackLedger:
        return TieredChargebackLedger(
            code=self.code,
            title=self.title,
            notes=self.notes,
            sequence=self.sequence,
            retries=self.retries,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_chargeback_ledger(code: str, title: str) -> TieredChargebackLedger:
    """Starts a tiered chargeback ledger in status new."""
    return TieredChargebackLedger(
        code=code,
        title=title,
        notes="",
        sequence=0,
        retries=0,
        contact_email="",
        status=TieredChargebackLedgerStatus.NEW,
    )


class TieredChargebackLedgerRule(Protocol):
    """A rule a tiered chargeback ledger must pass. Check returns its problems, or none."""

    def check(self, item: TieredChargebackLedger) -> list[str]: ...


@dataclass
class TieredChargebackLedgerRequiredCodeRule:
    message: str

    def check(self, item: TieredChargebackLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredChargebackLedgerContactEmailLengthRule:
    max_length: int

    def check(self, item: TieredChargebackLedger) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredChargebackLedgerNotesLengthRule:
    max_length: int

    def check(self, item: TieredChargebackLedger) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredChargebackLedgerTitleLengthRule:
    max_length: int

    def check(self, item: TieredChargebackLedger) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredChargebackLedgerRequiredNotesRule:
    message: str

    def check(self, item: TieredChargebackLedger) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredChargebackLedgerValidator:
    """Runs every rule of a tiered chargeback ledger."""

    rules: list[TieredChargebackLedgerRule]

    def validate(self, item: TieredChargebackLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredChargebackLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredChargebackLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_chargeback_ledger_validator() -> TieredChargebackLedgerValidator:
    return TieredChargebackLedgerValidator(
        rules=[TieredChargebackLedgerRequiredCodeRule(message="tiered chargeback ledger needs an entry"), TieredChargebackLedgerContactEmailLengthRule(max_length=3600), TieredChargebackLedgerNotesLengthRule(max_length=64), TieredChargebackLedgerTitleLengthRule(max_length=16), TieredChargebackLedgerRequiredNotesRule(message="tiered chargeback ledger needs a value")],
    )


@dataclass
class TieredChargebackLedgerView:
    """How screens and exports show a tiered chargeback ledger."""

    code_text: str
    title: str
    notes: str
    sequence_text: str
    retries: str
    contact_email_text: str
    status_label: str


def to_tiered_chargeback_ledger_view(item: TieredChargebackLedger) -> TieredChargebackLedgerView:
    return TieredChargebackLedgerView(
        code_text=item.code,
        title=item.title,
        notes=item.notes,
        sequence_text=str(item.sequence),
        retries=str(item.retries),
        contact_email_text=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_chargeback_ledger_views(items: list[TieredChargebackLedger]) -> list[TieredChargebackLedgerView]:
    views: list[TieredChargebackLedgerView] = []
    for item in items:
        views.append(to_tiered_chargeback_ledger_view(item))
    return views


def sum_tiered_chargeback_ledger_view(view: TieredChargebackLedgerView) -> float:
    parsed_sequence = int(view.sequence_text)
    parsed_retries = int(view.retries)
    return float(parsed_sequence) + float(parsed_retries)


def tiered_chargeback_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55615.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55615.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_tiered_chargeback_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_tiered_chargeback_ledger(score: float) -> str:
    """Names the band a tiered chargeback ledger score falls in."""
    if score < 11.8:
        return "watch"
    if score < 23.4:
        return "high"
    if score < 94.9:
        return "critical"
    return "elevated"


def summarize_idle_cluster_requests_for_ledger(items: list[IdleClusterRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_tiered_chargeback_ledgers_from_request(items: list[IdleClusterRequest]) -> list[TieredChargebackLedger]:
    out: list[TieredChargebackLedger] = []
    for item in items:
        derived = new_tiered_chargeback_ledger(item.code + "-next", item.label())
        out.append(derived)
    return out


def merge_tiered_chargeback_ledger(item: TieredChargebackLedger) -> str:
    return classify_idle_cluster_request(item.projected_exposure())
