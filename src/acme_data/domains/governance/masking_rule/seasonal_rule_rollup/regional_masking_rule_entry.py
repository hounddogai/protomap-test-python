"""Regional masking rule entries: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.request_agreement.adaptive_access_request_agreement import (
    AdaptiveAccessRequestAgreement,
)
from acme_data.domains.governance.access_request.request_agreement.weighted_access_request_proposal import (
    weighted_access_request_proposal_weight,
)
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class RegionalMaskingRuleEntryStatus(StrEnum):
    """Where a regional masking rule entry is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalMaskingRuleEntry:
    """A regional masking rule entry as the masking rule team keeps it."""

    code: str
    label: str
    limit: int
    discount: float
    visible: bool
    model_id: str
    watermark: int
    country: str
    attempts: int
    status: RegionalMaskingRuleEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalMaskingRuleEntryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalMaskingRuleEntryStatus) -> bool:
        match self.status:
            case RegionalMaskingRuleEntryStatus.PROPOSED:
                return next_ == RegionalMaskingRuleEntryStatus.REJECTED
            case RegionalMaskingRuleEntryStatus.APPROVED:
                match next_:
                    case RegionalMaskingRuleEntryStatus.REJECTED:
                        return True
                return False
            case RegionalMaskingRuleEntryStatus.REJECTED:
                return next_ == RegionalMaskingRuleEntryStatus.WITHDRAWN
        return False

    def move_to(self, next_: RegionalMaskingRuleEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional masking rule entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional masking rule entry'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.attempts) + self.discount, 2)

    def copy(self) -> RegionalMaskingRuleEntry:
        return RegionalMaskingRuleEntry(
            code=self.code,
            label=self.label,
            limit=self.limit,
            discount=self.discount,
            visible=self.visible,
            model_id=self.model_id,
            watermark=self.watermark,
            country=self.country,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_regional_masking_rule_entry(code: str, label: str) -> RegionalMaskingRuleEntry:
    """Starts a regional masking rule entry in status proposed."""
    return RegionalMaskingRuleEntry(
        code=code,
        label=label,
        limit=0,
        discount=0.0,
        visible=False,
        model_id="",
        watermark=0,
        country="",
        attempts=0,
        status=RegionalMaskingRuleEntryStatus.PROPOSED,
    )


class RegionalMaskingRuleEntryRule(Protocol):
    """A rule a regional masking rule entry must pass. Check returns its problems, or none."""

    def check(self, item: RegionalMaskingRuleEntry) -> list[str]: ...


@dataclass
class RegionalMaskingRuleEntryRequiredCodeRule:
    message: str

    def check(self, item: RegionalMaskingRuleEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMaskingRuleEntryCodePrefixRule:
    prefix: str

    def check(self, item: RegionalMaskingRuleEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalMaskingRuleEntryVisibleGuardRule:
    limit: int

    def check(self, item: RegionalMaskingRuleEntry) -> list[str]:
        if item.visible and item.limit > self.limit:
            return [f"limit {item.limit} exceeds {self.limit} while visible"]
        return []


@dataclass
class RegionalMaskingRuleEntryValidator:
    """Runs every rule of a regional masking rule entry."""

    rules: list[RegionalMaskingRuleEntryRule]

    def validate(self, item: RegionalMaskingRuleEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalMaskingRuleEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalMaskingRuleEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_masking_rule_entry_validator() -> RegionalMaskingRuleEntryValidator:
    return RegionalMaskingRuleEntryValidator(
        rules=[RegionalMaskingRuleEntryRequiredCodeRule(message="regional masking rule entry needs a value"), RegionalMaskingRuleEntryCodePrefixRule(prefix="ACM"), RegionalMaskingRuleEntryVisibleGuardRule(limit=120)],
    )


class RegionalMaskingRuleEntryFactor(Protocol):
    """One step of the regional masking rule entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalMaskingRuleEntry, value: float) -> float: ...


@dataclass
class MinimumRegionalMaskingRuleEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalMaskingRuleEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalMaskingRuleEntryDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: RegionalMaskingRuleEntry, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class TieredRegionalMaskingRuleEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalMaskingRuleEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRegionalMaskingRuleEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalMaskingRuleEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalMaskingRuleEntryEngine:
    """Runs the regional masking rule entry steps in order and keeps a trace of each."""

    steps: list[RegionalMaskingRuleEntryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalMaskingRuleEntry) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalMaskingRuleEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_masking_rule_entry_engine() -> RegionalMaskingRuleEntryEngine:
    return RegionalMaskingRuleEntryEngine(
        steps=[MinimumRegionalMaskingRuleEntryAdjuster(minimum=47.3), RegionalMaskingRuleEntryDiscountOffsetAdjuster(weight=0.91), TieredRegionalMaskingRuleEntryAdjuster(bounds=[923.0, 1315.0, 7078.0, 7389.0], rates=[1.01, 0.9, 1.04, 0.9]), RoundingRegionalMaskingRuleEntryAdjuster(step=0.5)],
        trace=[],
        floor=2.3,
        ceiling=30352.9,
    )


@dataclass
class RegionalMaskingRuleEntryView:
    """How screens and exports show a regional masking rule entry."""

    code: str
    label: str
    limit_text: str
    discount_text: str
    visible: str
    model_id: str
    watermark: str
    country: str
    attempts_text: str
    status_label: str


def to_regional_masking_rule_entry_view(item: RegionalMaskingRuleEntry) -> RegionalMaskingRuleEntryView:
    return RegionalMaskingRuleEntryView(
        code=item.code,
        label=truncate(item.label, 80),
        limit_text=str(item.limit),
        discount_text=format(item.discount, ".2f"),
        visible=f"{item.visible}",
        model_id=item.model_id,
        watermark=str(item.watermark),
        country=truncate(item.country, 120),
        attempts_text=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_regional_masking_rule_entry_views(
    items: list[RegionalMaskingRuleEntry],
) -> list[RegionalMaskingRuleEntryView]:
    views: list[RegionalMaskingRuleEntryView] = []
    for item in items:
        views.append(to_regional_masking_rule_entry_view(item))
    return views


def sum_regional_masking_rule_entry_view(view: RegionalMaskingRuleEntryView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_discount = float(view.discount_text)
    parsed_watermark = int(view.watermark)
    return float(parsed_limit) + parsed_discount + float(parsed_watermark)


def classify_regional_masking_rule_entry(score: float) -> str:
    """Names the band a regional masking rule entry score falls in."""
    if score < 4.6:
        return "elevated"
    if score < 71.9:
        return "critical"
    if score < 93.2:
        return "high"
    if score < 93.6:
        return "watch"
    return "low"


def regional_masking_rule_entry_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def regional_masking_rule_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7365.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7365.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_adaptive_access_request_agreements_for_entry(
    items: list[AdaptiveAccessRequestAgreement],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_regional_masking_rule_entries_from_agreement(
    items: list[AdaptiveAccessRequestAgreement],
) -> list[RegionalMaskingRuleEntry]:
    out: list[RegionalMaskingRuleEntry] = []
    for item in items:
        derived = new_regional_masking_rule_entry(item.code + "-next", item.label())
        out.append(derived)
    return out


def assign_regional_masking_rule_entry(item: RegionalMaskingRuleEntry) -> float:
    return weighted_access_request_proposal_weight(7, True)
