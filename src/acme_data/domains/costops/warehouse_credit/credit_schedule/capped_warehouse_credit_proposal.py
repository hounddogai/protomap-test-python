"""Capped warehouse credit proposals: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class CappedWarehouseCreditProposalStatus(StrEnum):
    """Where a capped warehouse credit proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedWarehouseCreditProposal:
    """The record of a capped warehouse credit proposal and its current status."""

    code: str
    title: str
    locale: str
    grace_days: int
    cost: float
    window_days: int
    threshold: float
    watermark: int
    owner_id: str
    schema_version: int
    version: int
    status: CappedWarehouseCreditProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedWarehouseCreditProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedWarehouseCreditProposalStatus) -> bool:
        match self.status:
            case CappedWarehouseCreditProposalStatus.IDLE:
                return next_ == CappedWarehouseCreditProposalStatus.DRAINING
            case CappedWarehouseCreditProposalStatus.WARMING:
                return next_ == CappedWarehouseCreditProposalStatus.READY or next_ == CappedWarehouseCreditProposalStatus.DRAINING
            case CappedWarehouseCreditProposalStatus.READY:
                match next_:
                    case CappedWarehouseCreditProposalStatus.DRAINING | CappedWarehouseCreditProposalStatus.STOPPED:
                        return True
                return False
            case CappedWarehouseCreditProposalStatus.DRAINING:
                match next_:
                    case CappedWarehouseCreditProposalStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedWarehouseCreditProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped warehouse credit proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_volume(self) -> float:
        return round(float(self.watermark) + self.threshold, 2)

    def copy(self) -> CappedWarehouseCreditProposal:
        return CappedWarehouseCreditProposal(
            code=self.code,
            title=self.title,
            locale=self.locale,
            grace_days=self.grace_days,
            cost=self.cost,
            window_days=self.window_days,
            threshold=self.threshold,
            watermark=self.watermark,
            owner_id=self.owner_id,
            schema_version=self.schema_version,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_capped_warehouse_credit_proposal(code: str, title: str) -> CappedWarehouseCreditProposal:
    """Starts a capped warehouse credit proposal in status idle."""
    return CappedWarehouseCreditProposal(
        code=code,
        title=title,
        locale="",
        grace_days=0,
        cost=0.0,
        window_days=0,
        threshold=0.0,
        watermark=0,
        owner_id="",
        schema_version=0,
        version=0,
        status=CappedWarehouseCreditProposalStatus.IDLE,
    )


class CappedWarehouseCreditProposalRule(Protocol):
    """A rule a capped warehouse credit proposal must pass. Check returns its problems, or none."""

    def check(self, item: CappedWarehouseCreditProposal) -> list[str]: ...


@dataclass
class CappedWarehouseCreditProposalRequiredOwnerIdRule:
    message: str

    def check(self, item: CappedWarehouseCreditProposal) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedWarehouseCreditProposalWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: CappedWarehouseCreditProposal) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedWarehouseCreditProposalTitleLengthRule:
    max_length: int

    def check(self, item: CappedWarehouseCreditProposal) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedWarehouseCreditProposalOwnerIdLengthRule:
    max_length: int

    def check(self, item: CappedWarehouseCreditProposal) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedWarehouseCreditProposalRequiredTitleRule:
    message: str

    def check(self, item: CappedWarehouseCreditProposal) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedWarehouseCreditProposalValidator:
    """Runs every rule of a capped warehouse credit proposal."""

    rules: list[CappedWarehouseCreditProposalRule]

    def validate(self, item: CappedWarehouseCreditProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedWarehouseCreditProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedWarehouseCreditProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_warehouse_credit_proposal_validator() -> CappedWarehouseCreditProposalValidator:
    return CappedWarehouseCreditProposalValidator(
        rules=[CappedWarehouseCreditProposalRequiredOwnerIdRule(message="capped warehouse credit proposal needs an entry"), CappedWarehouseCreditProposalWindowDaysRangeRule(min=64, max=80), CappedWarehouseCreditProposalTitleLengthRule(max_length=120), CappedWarehouseCreditProposalOwnerIdLengthRule(max_length=86400), CappedWarehouseCreditProposalRequiredTitleRule(message="capped warehouse credit proposal needs a value")],
    )


class CappedWarehouseCreditProposalStep(Protocol):
    """One step of the capped warehouse credit proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedWarehouseCreditProposal, value: float) -> float: ...


@dataclass
class FlaggedCappedWarehouseCreditProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedWarehouseCreditProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedWarehouseCreditProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedWarehouseCreditProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapCappedWarehouseCreditProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedWarehouseCreditProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CappedWarehouseCreditProposalEngine:
    """Runs the capped warehouse credit proposal steps in order and keeps a trace of each."""

    steps: list[CappedWarehouseCreditProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedWarehouseCreditProposal) -> float:
        current = item.net_volume()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedWarehouseCreditProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_warehouse_credit_proposal_engine(flags: Registry) -> CappedWarehouseCreditProposalEngine:
    return CappedWarehouseCreditProposalEngine(
        steps=[FlaggedCappedWarehouseCreditProposalAdjuster(flags=flags, flag="capped-warehouse-credit-proposal-default", percent=5.1), MinimumCappedWarehouseCreditProposalAdjuster(minimum=46.5), CapCappedWarehouseCreditProposalAdjuster(cap=45916.0)],
        trace=[],
        floor=1.0,
        ceiling=70857.9,
    )


@dataclass
class CappedWarehouseCreditProposalView:
    """How screens and exports show a capped warehouse credit proposal."""

    code_text: str
    title: str
    locale: str
    grace_days_text: str
    cost: str
    window_days: str
    threshold_text: str
    watermark: str
    owner_id: str
    schema_version_text: str
    version: str
    status_label: str


def to_capped_warehouse_credit_proposal_view(
    item: CappedWarehouseCreditProposal,
) -> CappedWarehouseCreditProposalView:
    return CappedWarehouseCreditProposalView(
        code_text=truncate(item.code, 120),
        title=item.title,
        locale=item.locale,
        grace_days_text=str(item.grace_days),
        cost=format(item.cost, ".2f"),
        window_days=str(item.window_days),
        threshold_text=format(item.threshold, ".2f"),
        watermark=str(item.watermark),
        owner_id=item.owner_id,
        schema_version_text=str(item.schema_version),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_capped_warehouse_credit_proposal_views(
    items: list[CappedWarehouseCreditProposal],
) -> list[CappedWarehouseCreditProposalView]:
    views: list[CappedWarehouseCreditProposalView] = []
    for item in items:
        views.append(to_capped_warehouse_credit_proposal_view(item))
    return views


def sum_capped_warehouse_credit_proposal_view(view: CappedWarehouseCreditProposalView) -> float:
    parsed_grace_days = int(view.grace_days_text)
    parsed_cost = float(view.cost)
    parsed_window_days = int(view.window_days)
    return float(parsed_grace_days) + parsed_cost + float(parsed_window_days)


def capped_warehouse_credit_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def classify_capped_warehouse_credit_proposal(score: float) -> str:
    """Names the band a capped warehouse credit proposal score falls in."""
    if score < 60.2:
        return "critical"
    if score < 67.7:
        return "low"
    if score < 92.8:
        return "elevated"
    return "watch"


def capped_warehouse_credit_proposal_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
