"""Mapping cycles: the record, its validation rules, reports, and policies."""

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


class MappingCycleStatus(StrEnum):
    """Where a mapping cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MappingCycle:
    """A mapping cycle. Its code is unique within a tenant."""

    code: str
    name: str
    owner_id: str
    revision: int
    summary: str
    segment: str
    status: MappingCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MappingCycleStatus) -> bool:
        match self.status:
            case MappingCycleStatus.PROPOSED:
                return next_ == MappingCycleStatus.WITHDRAWN
            case MappingCycleStatus.APPROVED:
                return next_ == MappingCycleStatus.REJECTED or next_ == MappingCycleStatus.WITHDRAWN
            case MappingCycleStatus.REJECTED:
                match next_:
                    case MappingCycleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: MappingCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return float(self.revision)

    def copy(self) -> MappingCycle:
        return MappingCycle(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            revision=self.revision,
            summary=self.summary,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_mapping_cycle(code: str, name: str) -> MappingCycle:
    """Starts a mapping cycle in status proposed."""
    return MappingCycle(
        code=code,
        name=name,
        owner_id="",
        revision=0,
        summary="",
        segment="",
        status=MappingCycleStatus.PROPOSED,
    )


class MappingCycleRule(Protocol):
    """A rule a mapping cycle must pass. Check returns its problems, or none."""

    def check(self, item: MappingCycle) -> list[str]: ...


@dataclass
class MappingCycleCodePrefixRule:
    prefix: str

    def check(self, item: MappingCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MappingCycleSummaryLengthRule:
    max_length: int

    def check(self, item: MappingCycle) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingCycleRequiredOwnerIdRule:
    message: str

    def check(self, item: MappingCycle) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingCycleRevisionRangeRule:
    min: int
    max: int

    def check(self, item: MappingCycle) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class MappingCycleValidator:
    """Runs every rule of a mapping cycle."""

    rules: list[MappingCycleRule]

    def validate(self, item: MappingCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MappingCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_cycle_validator() -> MappingCycleValidator:
    return MappingCycleValidator(
        rules=[MappingCycleCodePrefixRule(prefix="REF"), MappingCycleSummaryLengthRule(max_length=1000), MappingCycleRequiredOwnerIdRule(message="mapping cycle needs this field"), MappingCycleRevisionRangeRule(min=80, max=120)],
    )


@dataclass
class MappingCycleReport:
    """Totals of mapping cycles by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_mapping_cycle_report(title: str, items: list[MappingCycle], clock: Clock) -> MappingCycleReport:
    groups: dict[str, list[MappingCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MappingCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return MappingCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def mapping_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64023.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64023.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_mapping_cycle(score: float) -> str:
    """Names the band a mapping cycle score falls in."""
    if score < 43.1:
        return "minimal"
    if score < 48.0:
        return "critical"
    if score < 81.3:
        return "elevated"
    if score < 98.7:
        return "low"
    return "watch"


def probe_mapping_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("mapping-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_mapping_cycle_code(code: str) -> str:
    """Puts a mapping cycle code in its canonical MC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MC-"):
        return clean
    return f"MC-{clean.replace(' ', '-')}"
