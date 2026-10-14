"""Incident entries: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IncidentEntryStatus(StrEnum):
    """Where a incident entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class IncidentEntry:
    """The record of a incident entry and its current status."""

    code: str
    label: str
    archived: bool
    partition: str
    phone: str
    sequence: int
    weight: float
    cost: float
    feature_name: str
    quantity: int
    status: IncidentEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: IncidentEntryStatus) -> bool:
        match self.status:
            case IncidentEntryStatus.REQUESTED:
                return next_ == IncidentEntryStatus.REVOKED or next_ == IncidentEntryStatus.EXPIRED
            case IncidentEntryStatus.GRANTED:
                return next_ == IncidentEntryStatus.REVOKED or next_ == IncidentEntryStatus.EXPIRED
            case IncidentEntryStatus.REVOKED:
                match next_:
                    case IncidentEntryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: IncidentEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_value(self) -> float:
        return round(self.weight - float(self.quantity), 2)

    def copy(self) -> IncidentEntry:
        return IncidentEntry(
            code=self.code,
            label=self.label,
            archived=self.archived,
            partition=self.partition,
            phone=self.phone,
            sequence=self.sequence,
            weight=self.weight,
            cost=self.cost,
            feature_name=self.feature_name,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_incident_entry(code: str, label: str) -> IncidentEntry:
    """Starts a incident entry in status requested."""
    return IncidentEntry(
        code=code,
        label=label,
        archived=False,
        partition="",
        phone="",
        sequence=0,
        weight=0.0,
        cost=0.0,
        feature_name="",
        quantity=0,
        status=IncidentEntryStatus.REQUESTED,
    )


class IncidentEntryRule(Protocol):
    """A rule a incident entry must pass. Check returns its problems, or none."""

    def check(self, item: IncidentEntry) -> list[str]: ...


@dataclass
class IncidentEntryCodePrefixRule:
    prefix: str

    def check(self, item: IncidentEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IncidentEntryRequiredPhoneRule:
    message: str

    def check(self, item: IncidentEntry) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentEntryRequiredPartitionRule:
    message: str

    def check(self, item: IncidentEntry) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentEntryWeightRangeRule:
    min: float
    max: float

    def check(self, item: IncidentEntry) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IncidentEntryValidator:
    """Runs every rule of a incident entry."""

    rules: list[IncidentEntryRule]

    def validate(self, item: IncidentEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IncidentEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_entry_validator() -> IncidentEntryValidator:
    return IncidentEntryValidator(
        rules=[IncidentEntryCodePrefixRule(prefix="OPS"), IncidentEntryRequiredPhoneRule(message="incident entry needs this field"), IncidentEntryRequiredPartitionRule(message="incident entry needs an entry"), IncidentEntryWeightRangeRule(min=7.1, max=2075.5)],
    )


@dataclass
class IncidentEntryReport:
    """Totals of incident entries by label."""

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


def build_incident_entry_report(title: str, items: list[IncidentEntry], clock: Clock) -> IncidentEntryReport:
    groups: dict[str, list[IncidentEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IncidentEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return IncidentEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def incident_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def classify_incident_entry(score: float) -> str:
    """Names the band a incident entry score falls in."""
    if score < 13.1:
        return "high"
    if score < 16.6:
        return "medium"
    if score < 99.5:
        return "watch"
    return "low"


def incident_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86909.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86909.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_incident_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("incident-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
