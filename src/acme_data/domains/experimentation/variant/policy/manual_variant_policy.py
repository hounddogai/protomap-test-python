"""Manual variant policies: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.claim.fallback_guardrail_claim import FallbackGuardrailClaim
from acme_data.domains.experimentation.guardrail.claim.weighted_guardrail_quota import (
    classify_weighted_guardrail_quota,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualVariantPolicyStatus(StrEnum):
    """Where a manual variant policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ManualVariantPolicy:
    """The record of a manual variant policy and its current status."""

    code: str
    title: str
    description: str
    retries: int
    discount: float
    sequence: int
    job_id: str
    status: ManualVariantPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualVariantPolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ManualVariantPolicyStatus) -> bool:
        match self.status:
            case ManualVariantPolicyStatus.PLANNED:
                match next_:
                    case ManualVariantPolicyStatus.IN_PROGRESS | ManualVariantPolicyStatus.COMPLETED:
                        return True
                return False
            case ManualVariantPolicyStatus.SCHEDULED:
                return next_ == ManualVariantPolicyStatus.CANCELLED
            case ManualVariantPolicyStatus.IN_PROGRESS:
                match next_:
                    case ManualVariantPolicyStatus.COMPLETED | ManualVariantPolicyStatus.CANCELLED:
                        return True
                return False
            case ManualVariantPolicyStatus.COMPLETED:
                match next_:
                    case ManualVariantPolicyStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualVariantPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual variant policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual variant policy'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.sequence) * float(self.retries), 2)

    def copy(self) -> ManualVariantPolicy:
        return ManualVariantPolicy(
            code=self.code,
            title=self.title,
            description=self.description,
            retries=self.retries,
            discount=self.discount,
            sequence=self.sequence,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_variant_policy(code: str, title: str) -> ManualVariantPolicy:
    """Starts a manual variant policy in status planned."""
    return ManualVariantPolicy(
        code=code,
        title=title,
        description="",
        retries=0,
        discount=0.0,
        sequence=0,
        job_id="",
        status=ManualVariantPolicyStatus.PLANNED,
    )


class ManualVariantPolicyRule(Protocol):
    """A rule a manual variant policy must pass. Check returns its problems, or none."""

    def check(self, item: ManualVariantPolicy) -> list[str]: ...


@dataclass
class ManualVariantPolicyRequiredJobIdRule:
    message: str

    def check(self, item: ManualVariantPolicy) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualVariantPolicyDescriptionLengthRule:
    max_length: int

    def check(self, item: ManualVariantPolicy) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualVariantPolicyRequiredCodeRule:
    message: str

    def check(self, item: ManualVariantPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualVariantPolicyValidator:
    """Runs every rule of a manual variant policy."""

    rules: list[ManualVariantPolicyRule]

    def validate(self, item: ManualVariantPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualVariantPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualVariantPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_variant_policy_validator() -> ManualVariantPolicyValidator:
    return ManualVariantPolicyValidator(
        rules=[ManualVariantPolicyRequiredJobIdRule(message="manual variant policy needs a value"), ManualVariantPolicyDescriptionLengthRule(max_length=120), ManualVariantPolicyRequiredCodeRule(message="manual variant policy needs an entry")],
    )


class ManualVariantPolicyStep(Protocol):
    """One step of the manual variant policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualVariantPolicy, value: float) -> float: ...


@dataclass
class PercentManualVariantPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualVariantPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualVariantPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualVariantPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapManualVariantPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualVariantPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleManualVariantPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ManualVariantPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredManualVariantPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualVariantPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingManualVariantPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualVariantPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualVariantPolicyEngine:
    """Runs the manual variant policy steps in order and keeps a trace of each."""

    steps: list[ManualVariantPolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualVariantPolicy) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualVariantPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_variant_policy_engine() -> ManualVariantPolicyEngine:
    return ManualVariantPolicyEngine(
        steps=[PercentManualVariantPolicyAdjuster(percent=-5.3), MinimumManualVariantPolicyAdjuster(minimum=21.0), CapManualVariantPolicyAdjuster(cap=47968.0), TitleManualVariantPolicyAdjuster(factors={"central": 1.06, "south": 1.39, "east": 1.26}), TieredManualVariantPolicyAdjuster(bounds=[1193.0, 2993.0], rates=[0.88, 1.03]), RoundingManualVariantPolicyAdjuster(step=0.05)],
        trace=[],
        floor=2.7,
        ceiling=86962.2,
    )


@dataclass
class ManualVariantPolicyView:
    """How screens and exports show a manual variant policy."""

    code_text: str
    title: str
    description: str
    retries: str
    discount: str
    sequence: str
    job_id_text: str
    status_label: str


def to_manual_variant_policy_view(item: ManualVariantPolicy) -> ManualVariantPolicyView:
    return ManualVariantPolicyView(
        code_text=truncate(item.code, 40),
        title=item.title,
        description=truncate(item.description, 40),
        retries=str(item.retries),
        discount=format(item.discount, ".2f"),
        sequence=str(item.sequence),
        job_id_text=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_manual_variant_policy_views(items: list[ManualVariantPolicy]) -> list[ManualVariantPolicyView]:
    views: list[ManualVariantPolicyView] = []
    for item in items:
        views.append(to_manual_variant_policy_view(item))
    return views


def sum_manual_variant_policy_view(view: ManualVariantPolicyView) -> float:
    parsed_retries = int(view.retries)
    parsed_discount = float(view.discount)
    parsed_sequence = int(view.sequence)
    return float(parsed_retries) + parsed_discount + float(parsed_sequence)


@dataclass
class ManualVariantPolicyReport:
    """Totals of manual variant policies by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_manual_variant_policy_report(
    title: str,
    items: list[ManualVariantPolicy],
    clock: Clock,
) -> ManualVariantPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualVariantPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_manual_variant_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_variant_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_fallback_guardrail_claims_for_policy(items: list[FallbackGuardrailClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_manual_variant_policies_from_claim(items: list[FallbackGuardrailClaim]) -> list[ManualVariantPolicy]:
    out: list[ManualVariantPolicy] = []
    for item in items:
        derived = new_manual_variant_policy(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def compute_manual_variant_policy(item: ManualVariantPolicy) -> str:
    return classify_weighted_guardrail_quota(item.net_value())
