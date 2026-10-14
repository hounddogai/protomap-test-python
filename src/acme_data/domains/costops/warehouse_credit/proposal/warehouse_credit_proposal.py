"""Warehouse credit proposals: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class WarehouseCreditProposalStatus(StrEnum):
    """Where a warehouse credit proposal is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WarehouseCreditProposal:
    """The record of a warehouse credit proposal and its current status."""

    code: str
    label: str
    version: int
    model_id: str
    watermark: int
    status: WarehouseCreditProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditProposalStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditProposalStatus) -> bool:
        match self.status:
            case WarehouseCreditProposalStatus.DRAFT:
                return next_ == WarehouseCreditProposalStatus.CLOSED
            case WarehouseCreditProposalStatus.PENDING:
                return next_ == WarehouseCreditProposalStatus.ACTIVE
            case WarehouseCreditProposalStatus.ACTIVE:
                match next_:
                    case WarehouseCreditProposalStatus.SUSPENDED | WarehouseCreditProposalStatus.CLOSED:
                        return True
                return False
            case WarehouseCreditProposalStatus.SUSPENDED:
                return next_ == WarehouseCreditProposalStatus.CLOSED
        return False

    def move_to(self, next_: WarehouseCreditProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_volume(self) -> float:
        return round(float(self.watermark) + float(self.version), 2)

    def copy(self) -> WarehouseCreditProposal:
        return WarehouseCreditProposal(
            code=self.code,
            label=self.label,
            version=self.version,
            model_id=self.model_id,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_warehouse_credit_proposal(code: str, label: str) -> WarehouseCreditProposal:
    """Starts a warehouse credit proposal in status draft."""
    return WarehouseCreditProposal(
        code=code,
        label=label,
        version=0,
        model_id="",
        watermark=0,
        status=WarehouseCreditProposalStatus.DRAFT,
    )


class WarehouseCreditProposalRule(Protocol):
    """A rule a warehouse credit proposal must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditProposal) -> list[str]: ...


@dataclass
class WarehouseCreditProposalCodePrefixRule:
    prefix: str

    def check(self, item: WarehouseCreditProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WarehouseCreditProposalRequiredLabelRule:
    message: str

    def check(self, item: WarehouseCreditProposal) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditProposalRequiredCodeRule:
    message: str

    def check(self, item: WarehouseCreditProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditProposalCodeLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditProposalRequiredModelIdRule:
    message: str

    def check(self, item: WarehouseCreditProposal) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditProposalValidator:
    """Runs every rule of a warehouse credit proposal."""

    rules: list[WarehouseCreditProposalRule]

    def validate(self, item: WarehouseCreditProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WarehouseCreditProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_proposal_validator() -> WarehouseCreditProposalValidator:
    return WarehouseCreditProposalValidator(
        rules=[WarehouseCreditProposalCodePrefixRule(prefix="ACM"), WarehouseCreditProposalRequiredLabelRule(message="warehouse credit proposal needs a value"), WarehouseCreditProposalRequiredCodeRule(message="warehouse credit proposal needs this field"), WarehouseCreditProposalCodeLengthRule(max_length=86400), WarehouseCreditProposalRequiredModelIdRule(message="warehouse credit proposal needs an entry")],
    )


class WarehouseCreditProposalAdjuster(Protocol):
    """One step of the warehouse credit proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditProposal, value: float) -> float: ...


@dataclass
class PercentWarehouseCreditProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WarehouseCreditProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedWarehouseCreditProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WarehouseCreditProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WarehouseCreditProposalWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: WarehouseCreditProposal, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class TieredWarehouseCreditProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WarehouseCreditProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingWarehouseCreditProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WarehouseCreditProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WarehouseCreditProposalEngine:
    """Runs the warehouse credit proposal steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WarehouseCreditProposal) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WarehouseCreditProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_warehouse_credit_proposal_engine(flags: Registry) -> WarehouseCreditProposalEngine:
    return WarehouseCreditProposalEngine(
        steps=[PercentWarehouseCreditProposalAdjuster(percent=24.8), FlaggedWarehouseCreditProposalAdjuster(flags=flags, flag="warehouse-credit-proposal-strict", percent=-5.5), WarehouseCreditProposalWatermarkOffsetAdjuster(weight=0.93), TieredWarehouseCreditProposalAdjuster(bounds=[6829.0, 7907.0], rates=[0.83, 0.99]), RoundingWarehouseCreditProposalAdjuster(step=0.1)],
        trace=[],
        floor=3.6,
        ceiling=97625.4,
    )


@dataclass
class WarehouseCreditProposalView:
    """How screens and exports show a warehouse credit proposal."""

    code: str
    label: str
    version: str
    model_id_text: str
    watermark: str
    status_label: str


def to_warehouse_credit_proposal_view(item: WarehouseCreditProposal) -> WarehouseCreditProposalView:
    return WarehouseCreditProposalView(
        code=item.code,
        label=item.label,
        version=str(item.version),
        model_id_text=item.model_id,
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_warehouse_credit_proposal_views(items: list[WarehouseCreditProposal]) -> list[WarehouseCreditProposalView]:
    views: list[WarehouseCreditProposalView] = []
    for item in items:
        views.append(to_warehouse_credit_proposal_view(item))
    return views


def sum_warehouse_credit_proposal_view(view: WarehouseCreditProposalView) -> float:
    parsed_version = int(view.version)
    parsed_watermark = int(view.watermark)
    return float(parsed_version) + float(parsed_watermark)


def warehouse_credit_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def classify_warehouse_credit_proposal(score: float) -> str:
    """Names the band a warehouse credit proposal score falls in."""
    if score < 12.3:
        return "watch"
    if score < 22.6:
        return "ok"
    if score < 77.6:
        return "low"
    return "elevated"


def warehouse_credit_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59072.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59072.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_warehouse_credit_proposal_code(code: str) -> str:
    """Puts a warehouse credit proposal code in its canonical WCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCP-"):
        return clean
    return f"WCP-{clean.replace(' ', '-')}"
