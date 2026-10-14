"""Primary dead letter reservations: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryDeadLetterReservationStatus(StrEnum):
    """Where a primary dead letter reservation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PrimaryDeadLetterReservation:
    """The record of a primary dead letter reservation and its current status."""

    code: str
    name: str
    summary: str
    weight: float
    dataset_id: str
    status: PrimaryDeadLetterReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryDeadLetterReservationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryDeadLetterReservationStatus) -> bool:
        match self.status:
            case PrimaryDeadLetterReservationStatus.REQUESTED:
                return next_ == PrimaryDeadLetterReservationStatus.REVOKED
            case PrimaryDeadLetterReservationStatus.GRANTED:
                return next_ == PrimaryDeadLetterReservationStatus.REVOKED
            case PrimaryDeadLetterReservationStatus.REVOKED:
                match next_:
                    case PrimaryDeadLetterReservationStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryDeadLetterReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary dead letter reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return self.weight

    def copy(self) -> PrimaryDeadLetterReservation:
        return PrimaryDeadLetterReservation(
            code=self.code,
            name=self.name,
            summary=self.summary,
            weight=self.weight,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_dead_letter_reservation(code: str, name: str) -> PrimaryDeadLetterReservation:
    """Starts a primary dead letter reservation in status requested."""
    return PrimaryDeadLetterReservation(
        code=code,
        name=name,
        summary="",
        weight=0.0,
        dataset_id="",
        status=PrimaryDeadLetterReservationStatus.REQUESTED,
    )


class PrimaryDeadLetterReservationRule(Protocol):
    """A rule a primary dead letter reservation must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryDeadLetterReservation) -> list[str]: ...


@dataclass
class PrimaryDeadLetterReservationRequiredDatasetIdRule:
    message: str

    def check(self, item: PrimaryDeadLetterReservation) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryDeadLetterReservationCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryDeadLetterReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryDeadLetterReservationRequiredCodeRule:
    message: str

    def check(self, item: PrimaryDeadLetterReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryDeadLetterReservationCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryDeadLetterReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryDeadLetterReservationValidator:
    """Runs every rule of a primary dead letter reservation."""

    rules: list[PrimaryDeadLetterReservationRule]

    def validate(self, item: PrimaryDeadLetterReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryDeadLetterReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryDeadLetterReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_dead_letter_reservation_validator() -> PrimaryDeadLetterReservationValidator:
    return PrimaryDeadLetterReservationValidator(
        rules=[PrimaryDeadLetterReservationRequiredDatasetIdRule(message="primary dead letter reservation needs an entry"), PrimaryDeadLetterReservationCodePrefixRule(prefix="REF"), PrimaryDeadLetterReservationRequiredCodeRule(message="primary dead letter reservation needs a value"), PrimaryDeadLetterReservationCodeLengthRule(max_length=64)],
    )


@dataclass
class PrimaryDeadLetterReservationReport:
    """Totals of primary dead letter reservations by name."""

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


def build_primary_dead_letter_reservation_report(
    title: str,
    items: list[PrimaryDeadLetterReservation],
    clock: Clock,
) -> PrimaryDeadLetterReservationReport:
    groups: dict[str, list[PrimaryDeadLetterReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryDeadLetterReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PrimaryDeadLetterReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_primary_dead_letter_reservation(score: float) -> str:
    """Names the band a primary dead letter reservation score falls in."""
    if score < 15.6:
        return "medium"
    if score < 35.5:
        return "elevated"
    if score < 66.6:
        return "low"
    if score < 88.1:
        return "minimal"
    return "ok"


def primary_dead_letter_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def probe_primary_dead_letter_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-dead-letter-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_primary_dead_letter_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
