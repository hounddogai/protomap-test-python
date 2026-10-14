"""Primary purpose proposals: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryPurposeProposalStatus(StrEnum):
    """Where a primary purpose proposal is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PrimaryPurposeProposal:
    """One primary purpose proposal, with what the planners need to act on it."""

    code: str
    title: str
    watermark: int
    null_ratio: float
    currency: str
    version: int
    weight: float
    starts_at: int
    budget: float
    country: str
    status: PrimaryPurposeProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryPurposeProposalStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryPurposeProposalStatus) -> bool:
        match self.status:
            case PrimaryPurposeProposalStatus.REQUESTED:
                match next_:
                    case PrimaryPurposeProposalStatus.GRANTED | PrimaryPurposeProposalStatus.REVOKED:
                        return True
                return False
            case PrimaryPurposeProposalStatus.GRANTED:
                return next_ == PrimaryPurposeProposalStatus.REVOKED
            case PrimaryPurposeProposalStatus.REVOKED:
                return next_ == PrimaryPurposeProposalStatus.EXPIRED
        return False

    def move_to(self, next_: PrimaryPurposeProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary purpose proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'primary purpose proposal'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.watermark) + self.weight, 2)

    def copy(self) -> PrimaryPurposeProposal:
        return PrimaryPurposeProposal(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            null_ratio=self.null_ratio,
            currency=self.currency,
            version=self.version,
            weight=self.weight,
            starts_at=self.starts_at,
            budget=self.budget,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_primary_purpose_proposal(code: str, title: str) -> PrimaryPurposeProposal:
    """Starts a primary purpose proposal in status requested."""
    return PrimaryPurposeProposal(
        code=code,
        title=title,
        watermark=0,
        null_ratio=0.0,
        currency="",
        version=0,
        weight=0.0,
        starts_at=0,
        budget=0.0,
        country="",
        status=PrimaryPurposeProposalStatus.REQUESTED,
    )


class PrimaryPurposeProposalRule(Protocol):
    """A rule a primary purpose proposal must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryPurposeProposal) -> list[str]: ...


@dataclass
class PrimaryPurposeProposalTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryPurposeProposal) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryPurposeProposalRequiredTitleRule:
    message: str

    def check(self, item: PrimaryPurposeProposal) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryPurposeProposalCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryPurposeProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryPurposeProposalCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryPurposeProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryPurposeProposalNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryPurposeProposal) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class PrimaryPurposeProposalRequiredCodeRule:
    message: str

    def check(self, item: PrimaryPurposeProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryPurposeProposalValidator:
    """Runs every rule of a primary purpose proposal."""

    rules: list[PrimaryPurposeProposalRule]

    def validate(self, item: PrimaryPurposeProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryPurposeProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryPurposeProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_purpose_proposal_validator() -> PrimaryPurposeProposalValidator:
    return PrimaryPurposeProposalValidator(
        rules=[PrimaryPurposeProposalTitleLengthRule(max_length=1000), PrimaryPurposeProposalRequiredTitleRule(message="primary purpose proposal needs this field"), PrimaryPurposeProposalCodeLengthRule(max_length=32), PrimaryPurposeProposalCodePrefixRule(prefix="Q"), PrimaryPurposeProposalNullRatioRangeRule(min=8.3, max=2502.9), PrimaryPurposeProposalRequiredCodeRule(message="primary purpose proposal needs an entry")],
    )


class PrimaryPurposeProposalAdjuster(Protocol):
    """One step of the primary purpose proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryPurposeProposal, value: float) -> float: ...


@dataclass
class MinimumPrimaryPurposeProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryPurposeProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryPurposeProposalBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: PrimaryPurposeProposal, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class CountryPrimaryPurposeProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: PrimaryPurposeProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentPrimaryPurposeProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryPurposeProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryPurposeProposalEngine:
    """Runs the primary purpose proposal steps in order and keeps a trace of each."""

    steps: list[PrimaryPurposeProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryPurposeProposal) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryPurposeProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_purpose_proposal_engine() -> PrimaryPurposeProposalEngine:
    return PrimaryPurposeProposalEngine(
        steps=[MinimumPrimaryPurposeProposalAdjuster(minimum=42.6), PrimaryPurposeProposalBudgetOffsetAdjuster(weight=1.58), CountryPrimaryPurposeProposalAdjuster(factors={"central": 1.36, "online": 1.11, "south": 1.38}), PercentPrimaryPurposeProposalAdjuster(percent=20.1)],
        trace=[],
        floor=0.7,
        ceiling=86592.4,
    )


@dataclass
class PrimaryPurposeProposalReport:
    """Totals of primary purpose proposals by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_primary_purpose_proposal_report(
    title: str,
    items: list[PrimaryPurposeProposal],
    clock: Clock,
) -> PrimaryPurposeProposalReport:
    groups: dict[str, list[PrimaryPurposeProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryPurposeProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return PrimaryPurposeProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_purpose_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64735.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64735.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_primary_purpose_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_primary_purpose_proposal_code(code: str) -> str:
    """Puts a primary purpose proposal code in its canonical PPP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPP-"):
        return clean
    return f"PPP-{clean.replace(' ', '-')}"
