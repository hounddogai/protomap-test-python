"""Strict analysis proposals: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StrictAnalysisProposalStatus(StrEnum):
    """Where a strict analysis proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictAnalysisProposal:
    """A strict analysis proposal. Its code is unique within a tenant."""

    code: str
    name: str
    region: str
    margin: float
    locale: str
    archived: bool
    null_ratio: float
    amount: float
    timezone: str
    status: StrictAnalysisProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictAnalysisProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictAnalysisProposalStatus) -> bool:
        match self.status:
            case StrictAnalysisProposalStatus.IDLE:
                return next_ == StrictAnalysisProposalStatus.DRAINING
            case StrictAnalysisProposalStatus.WARMING:
                match next_:
                    case StrictAnalysisProposalStatus.READY | StrictAnalysisProposalStatus.DRAINING:
                        return True
                return False
            case StrictAnalysisProposalStatus.READY:
                match next_:
                    case StrictAnalysisProposalStatus.STOPPED:
                        return True
                return False
            case StrictAnalysisProposalStatus.DRAINING:
                match next_:
                    case StrictAnalysisProposalStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictAnalysisProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict analysis proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_total(self) -> float:
        return round(self.null_ratio * self.margin, 2)

    def copy(self) -> StrictAnalysisProposal:
        return StrictAnalysisProposal(
            code=self.code,
            name=self.name,
            region=self.region,
            margin=self.margin,
            locale=self.locale,
            archived=self.archived,
            null_ratio=self.null_ratio,
            amount=self.amount,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_strict_analysis_proposal(code: str, name: str) -> StrictAnalysisProposal:
    """Starts a strict analysis proposal in status idle."""
    return StrictAnalysisProposal(
        code=code,
        name=name,
        region="",
        margin=0.0,
        locale="",
        archived=False,
        null_ratio=0.0,
        amount=0.0,
        timezone="",
        status=StrictAnalysisProposalStatus.IDLE,
    )


class StrictAnalysisProposalRule(Protocol):
    """A rule a strict analysis proposal must pass. Check returns its problems, or none."""

    def check(self, item: StrictAnalysisProposal) -> list[str]: ...


@dataclass
class StrictAnalysisProposalNameLengthRule:
    max_length: int

    def check(self, item: StrictAnalysisProposal) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictAnalysisProposalMarginRangeRule:
    min: float
    max: float

    def check(self, item: StrictAnalysisProposal) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class StrictAnalysisProposalLocaleLengthRule:
    max_length: int

    def check(self, item: StrictAnalysisProposal) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictAnalysisProposalArchivedGuardRule:
    limit: float

    def check(self, item: StrictAnalysisProposal) -> list[str]:
        if item.archived and item.margin > self.limit:
            return [f"margin {item.margin} exceeds {self.limit} while archived"]
        return []


@dataclass
class StrictAnalysisProposalValidator:
    """Runs every rule of a strict analysis proposal."""

    rules: list[StrictAnalysisProposalRule]

    def validate(self, item: StrictAnalysisProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictAnalysisProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictAnalysisProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_analysis_proposal_validator() -> StrictAnalysisProposalValidator:
    return StrictAnalysisProposalValidator(
        rules=[StrictAnalysisProposalNameLengthRule(max_length=64), StrictAnalysisProposalMarginRangeRule(min=2.9, max=3230.5), StrictAnalysisProposalLocaleLengthRule(max_length=64), StrictAnalysisProposalArchivedGuardRule(limit=2.7)],
    )


class StrictAnalysisProposalModifier(Protocol):
    """One step of the strict analysis proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictAnalysisProposal, value: float) -> float: ...


@dataclass
class MinimumStrictAnalysisProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictAnalysisProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedStrictAnalysisProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictAnalysisProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStrictAnalysisProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictAnalysisProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictAnalysisProposalEngine:
    """Runs the strict analysis proposal steps in order and keeps a trace of each."""

    steps: list[StrictAnalysisProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictAnalysisProposal) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictAnalysisProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_analysis_proposal_engine(flags: Registry) -> StrictAnalysisProposalEngine:
    return StrictAnalysisProposalEngine(
        steps=[MinimumStrictAnalysisProposalAdjuster(minimum=10.1), FlaggedStrictAnalysisProposalAdjuster(flags=flags, flag="strict-analysis-proposal-lenient", percent=9.4), TieredStrictAnalysisProposalAdjuster(bounds=[4128.0, 5408.0, 6187.0, 7423.0], rates=[1.08, 0.99, 1.16, 0.93])],
        trace=[],
        floor=4.3,
        ceiling=19420.1,
    )


@dataclass
class StrictAnalysisProposalView:
    """How screens and exports show a strict analysis proposal."""

    code: str
    name: str
    region_text: str
    margin_text: str
    locale_text: str
    archived: str
    null_ratio: str
    amount_text: str
    timezone: str
    status_label: str


def to_strict_analysis_proposal_view(item: StrictAnalysisProposal) -> StrictAnalysisProposalView:
    return StrictAnalysisProposalView(
        code=item.code,
        name=truncate(item.name, 64),
        region_text=item.region,
        margin_text=format(item.margin, ".2f"),
        locale_text=truncate(item.locale, 64),
        archived=f"{item.archived}",
        null_ratio=format(item.null_ratio, ".2f"),
        amount_text=format(item.amount, ".2f"),
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_strict_analysis_proposal_views(items: list[StrictAnalysisProposal]) -> list[StrictAnalysisProposalView]:
    views: list[StrictAnalysisProposalView] = []
    for item in items:
        views.append(to_strict_analysis_proposal_view(item))
    return views


def sum_strict_analysis_proposal_view(view: StrictAnalysisProposalView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_null_ratio = float(view.null_ratio)
    parsed_amount = float(view.amount_text)
    return parsed_margin + parsed_null_ratio + parsed_amount


def probe_strict_analysis_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-analysis-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_strict_analysis_proposal_code(code: str) -> str:
    """Puts a strict analysis proposal code in its canonical SAP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SAP-"):
        return clean
    return f"SAP-{clean.replace(' ', '-')}"
