"""Certification proposals: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CertificationProposalStatus(StrEnum):
    """Where a certification proposal is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CertificationProposal:
    """One certification proposal, with what the planners need to act on it."""

    code: str
    name: str
    limit: int
    phone: str
    timezone: str
    status: CertificationProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationProposalStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CertificationProposalStatus) -> bool:
        match self.status:
            case CertificationProposalStatus.OPEN:
                match next_:
                    case CertificationProposalStatus.IN_REVIEW | CertificationProposalStatus.ARCHIVED:
                        return True
                return False
            case CertificationProposalStatus.IN_REVIEW:
                match next_:
                    case CertificationProposalStatus.RESOLVED | CertificationProposalStatus.ARCHIVED:
                        return True
                return False
            case CertificationProposalStatus.RESOLVED:
                match next_:
                    case CertificationProposalStatus.REOPENED | CertificationProposalStatus.ARCHIVED:
                        return True
                return False
            case CertificationProposalStatus.REOPENED:
                match next_:
                    case CertificationProposalStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return float(self.limit)

    def copy(self) -> CertificationProposal:
        return CertificationProposal(
            code=self.code,
            name=self.name,
            limit=self.limit,
            phone=self.phone,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_certification_proposal(code: str, name: str) -> CertificationProposal:
    """Starts a certification proposal in status open."""
    return CertificationProposal(
        code=code,
        name=name,
        limit=0,
        phone="",
        timezone="",
        status=CertificationProposalStatus.OPEN,
    )


class CertificationProposalRule(Protocol):
    """A rule a certification proposal must pass. Check returns its problems, or none."""

    def check(self, item: CertificationProposal) -> list[str]: ...


@dataclass
class CertificationProposalPhoneLengthRule:
    max_length: int

    def check(self, item: CertificationProposal) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationProposalCodePrefixRule:
    prefix: str

    def check(self, item: CertificationProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CertificationProposalTimezoneLengthRule:
    max_length: int

    def check(self, item: CertificationProposal) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationProposalRequiredNameRule:
    message: str

    def check(self, item: CertificationProposal) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationProposalCodeLengthRule:
    max_length: int

    def check(self, item: CertificationProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationProposalAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: CertificationProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is blocked"]
        return []


@dataclass
class CertificationProposalValidator:
    """Runs every rule of a certification proposal."""

    rules: list[CertificationProposalRule]

    def validate(self, item: CertificationProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CertificationProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_proposal_validator() -> CertificationProposalValidator:
    return CertificationProposalValidator(
        rules=[CertificationProposalPhoneLengthRule(max_length=255), CertificationProposalCodePrefixRule(prefix="ACM"), CertificationProposalTimezoneLengthRule(max_length=64), CertificationProposalRequiredNameRule(message="certification proposal needs this field"), CertificationProposalCodeLengthRule(max_length=32), CertificationProposalAllowedPhoneRule(allowed=["rolling"])],
    )


class CertificationProposalFactor(Protocol):
    """One step of the certification proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationProposal, value: float) -> float: ...


@dataclass
class CapCertificationProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CertificationProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameCertificationProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CertificationProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedCertificationProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CertificationProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentCertificationProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CertificationProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CertificationProposalEngine:
    """Runs the certification proposal steps in order and keeps a trace of each."""

    steps: list[CertificationProposalFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CertificationProposal) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CertificationProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_certification_proposal_engine(flags: Registry) -> CertificationProposalEngine:
    return CertificationProposalEngine(
        steps=[CapCertificationProposalAdjuster(cap=46684.0), NameCertificationProposalAdjuster(factors={"south": 0.78, "online": 1.0, "central": 0.98}), FlaggedCertificationProposalAdjuster(flags=flags, flag="certification-proposal-regional", percent=1.0), PercentCertificationProposalAdjuster(percent=-8.2)],
        trace=[],
        floor=3.3,
        ceiling=61283.4,
    )


@dataclass
class CertificationProposalView:
    """How screens and exports show a certification proposal."""

    code: str
    name: str
    limit: str
    phone_text: str
    timezone_text: str
    status_label: str


def to_certification_proposal_view(item: CertificationProposal) -> CertificationProposalView:
    return CertificationProposalView(
        code=item.code,
        name=truncate(item.name, 64),
        limit=str(item.limit),
        phone_text=truncate(item.phone, 120),
        timezone_text=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_certification_proposal_views(items: list[CertificationProposal]) -> list[CertificationProposalView]:
    views: list[CertificationProposalView] = []
    for item in items:
        views.append(to_certification_proposal_view(item))
    return views


def sum_certification_proposal_view(view: CertificationProposalView) -> float:
    parsed_limit = int(view.limit)
    return float(parsed_limit)


@dataclass
class CertificationProposalReport:
    """Totals of certification proposals by name."""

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


def build_certification_proposal_report(
    title: str,
    items: list[CertificationProposal],
    clock: Clock,
) -> CertificationProposalReport:
    groups: dict[str, list[CertificationProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CertificationProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return CertificationProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def certification_proposal_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def certification_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68741.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68741.0:
            break
        spent += amount
        accepted += 1
    return accepted
