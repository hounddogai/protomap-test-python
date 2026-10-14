"""Schedule ledgers: the record, its validation rules, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.baseline.manual_notebook_plan import manual_notebook_plan_bucket
from acme_data.domains.notebooks.notebook.baseline.notebook_window import NotebookWindow
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ScheduleLedgerStatus(StrEnum):
    """Where a schedule ledger is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduleLedger:
    """A schedule ledger as the schedule team keeps it."""

    code: str
    label: str
    ratio: float
    rate: float
    threshold: float
    status: ScheduleLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleLedgerStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduleLedgerStatus) -> bool:
        match self.status:
            case ScheduleLedgerStatus.CREATED:
                match next_:
                    case ScheduleLedgerStatus.PUBLISHED | ScheduleLedgerStatus.RETIRED:
                        return True
                return False
            case ScheduleLedgerStatus.VALIDATED:
                return next_ == ScheduleLedgerStatus.PUBLISHED or next_ == ScheduleLedgerStatus.RETIRED
            case ScheduleLedgerStatus.PUBLISHED:
                match next_:
                    case ScheduleLedgerStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduleLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_total(self) -> float:
        return round(self.rate - self.ratio, 2)

    def copy(self) -> ScheduleLedger:
        return ScheduleLedger(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            rate=self.rate,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_schedule_ledger(code: str, label: str) -> ScheduleLedger:
    """Starts a schedule ledger in status created."""
    return ScheduleLedger(
        code=code,
        label=label,
        ratio=0.0,
        rate=0.0,
        threshold=0.0,
        status=ScheduleLedgerStatus.CREATED,
    )


class ScheduleLedgerRule(Protocol):
    """A rule a schedule ledger must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleLedger) -> list[str]: ...


@dataclass
class ScheduleLedgerLabelLengthRule:
    max_length: int

    def check(self, item: ScheduleLedger) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleLedgerAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ScheduleLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is below minimum"]
        return []


@dataclass
class ScheduleLedgerCodeLengthRule:
    max_length: int

    def check(self, item: ScheduleLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleLedgerRequiredCodeRule:
    message: str

    def check(self, item: ScheduleLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleLedgerValidator:
    """Runs every rule of a schedule ledger."""

    rules: list[ScheduleLedgerRule]

    def validate(self, item: ScheduleLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduleLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_ledger_validator() -> ScheduleLedgerValidator:
    return ScheduleLedgerValidator(
        rules=[ScheduleLedgerLabelLengthRule(max_length=255), ScheduleLedgerAllowedLabelRule(allowed=[]), ScheduleLedgerCodeLengthRule(max_length=64), ScheduleLedgerRequiredCodeRule(message="schedule ledger needs a value")],
    )


def schedule_ledger_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_schedule_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_notebook_windows_for_ledger(items: list[NotebookWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_schedule_ledgers_from_window(items: list[NotebookWindow]) -> list[ScheduleLedger]:
    out: list[ScheduleLedger] = []
    for item in items:
        derived = new_schedule_ledger(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_schedule_ledger(item: ScheduleLedger) -> str:
    return manual_notebook_plan_bucket(item.projected_total())
