"""Mapping ledgers: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MappingLedgerStatus(StrEnum):
    """Where a mapping ledger is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MappingLedger:
    """One mapping ledger, with what the planners need to act on it."""

    code: str
    label: str
    external_ref: str
    created_at: int
    dataset_id: str
    visible: bool
    status: MappingLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingLedgerStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MappingLedgerStatus) -> bool:
        match self.status:
            case MappingLedgerStatus.PROPOSED:
                match next_:
                    case MappingLedgerStatus.REJECTED:
                        return True
                return False
            case MappingLedgerStatus.APPROVED:
                match next_:
                    case MappingLedgerStatus.WITHDRAWN:
                        return True
                return False
            case MappingLedgerStatus.REJECTED:
                return next_ == MappingLedgerStatus.WITHDRAWN
        return False

    def move_to(self, next_: MappingLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'mapping ledger'} {self.code}"

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> MappingLedger:
        return MappingLedger(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            created_at=self.created_at,
            dataset_id=self.dataset_id,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_mapping_ledger(code: str, label: str) -> MappingLedger:
    """Starts a mapping ledger in status proposed."""
    return MappingLedger(
        code=code,
        label=label,
        external_ref="",
        created_at=0,
        dataset_id="",
        visible=False,
        status=MappingLedgerStatus.PROPOSED,
    )


class MappingLedgerRule(Protocol):
    """A rule a mapping ledger must pass. Check returns its problems, or none."""

    def check(self, item: MappingLedger) -> list[str]: ...


@dataclass
class MappingLedgerDatasetIdLengthRule:
    max_length: int

    def check(self, item: MappingLedger) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingLedgerAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: MappingLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is expired"]
        return []


@dataclass
class MappingLedgerRequiredDatasetIdRule:
    message: str

    def check(self, item: MappingLedger) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingLedgerRequiredExternalRefRule:
    message: str

    def check(self, item: MappingLedger) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingLedgerVisibleGuardRule:
    limit: int

    def check(self, item: MappingLedger) -> list[str]:
        if item.visible and item.created_at > self.limit:
            return [f"created at {item.created_at} exceeds {self.limit} while visible"]
        return []


@dataclass
class MappingLedgerValidator:
    """Runs every rule of a mapping ledger."""

    rules: list[MappingLedgerRule]

    def validate(self, item: MappingLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MappingLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_ledger_validator() -> MappingLedgerValidator:
    return MappingLedgerValidator(
        rules=[MappingLedgerDatasetIdLengthRule(max_length=86400), MappingLedgerAllowedExternalRefRule(allowed=["lenient"]), MappingLedgerRequiredDatasetIdRule(message="mapping ledger needs a value"), MappingLedgerRequiredExternalRefRule(message="mapping ledger needs this field"), MappingLedgerVisibleGuardRule(limit=1000)],
    )


@dataclass
class MappingLedgerReport:
    """Totals of mapping ledgers by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_mapping_ledger_report(title: str, items: list[MappingLedger], clock: Clock) -> MappingLedgerReport:
    groups: dict[str, list[MappingLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MappingLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return MappingLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_mapping_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("mapping-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_mapping_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def mapping_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 25409.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 25409.0:
            break
        spent += amount
        accepted += 1
    return accepted
