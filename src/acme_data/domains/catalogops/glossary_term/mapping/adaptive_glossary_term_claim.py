"""Adaptive glossary term claims: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.exception.capped_domain_claim import CappedDomainClaim
from acme_data.domains.catalogops.domain.exception.primary_domain_group import primary_domain_group_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveGlossaryTermClaimStatus(StrEnum):
    """Where a adaptive glossary term claim is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveGlossaryTermClaim:
    """A adaptive glossary term claim. Its code is unique within a tenant."""

    code: str
    name: str
    amount: float
    discount: float
    summary: str
    contact_email: str
    margin: float
    status: AdaptiveGlossaryTermClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveGlossaryTermClaimStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveGlossaryTermClaimStatus) -> bool:
        match self.status:
            case AdaptiveGlossaryTermClaimStatus.OPEN:
                match next_:
                    case AdaptiveGlossaryTermClaimStatus.IN_REVIEW | AdaptiveGlossaryTermClaimStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveGlossaryTermClaimStatus.IN_REVIEW:
                match next_:
                    case AdaptiveGlossaryTermClaimStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveGlossaryTermClaimStatus.RESOLVED:
                match next_:
                    case AdaptiveGlossaryTermClaimStatus.REOPENED:
                        return True
                return False
            case AdaptiveGlossaryTermClaimStatus.REOPENED:
                match next_:
                    case AdaptiveGlossaryTermClaimStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveGlossaryTermClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive glossary term claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_volume(self) -> float:
        return round(self.amount - self.discount, 2)

    def copy(self) -> AdaptiveGlossaryTermClaim:
        return AdaptiveGlossaryTermClaim(
            code=self.code,
            name=self.name,
            amount=self.amount,
            discount=self.discount,
            summary=self.summary,
            contact_email=self.contact_email,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_glossary_term_claim(code: str, name: str) -> AdaptiveGlossaryTermClaim:
    """Starts a adaptive glossary term claim in status open."""
    return AdaptiveGlossaryTermClaim(
        code=code,
        name=name,
        amount=0.0,
        discount=0.0,
        summary="",
        contact_email="",
        margin=0.0,
        status=AdaptiveGlossaryTermClaimStatus.OPEN,
    )


class AdaptiveGlossaryTermClaimRule(Protocol):
    """A rule a adaptive glossary term claim must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveGlossaryTermClaim) -> list[str]: ...


@dataclass
class AdaptiveGlossaryTermClaimRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveGlossaryTermClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveGlossaryTermClaimRequiredContactEmailRule:
    message: str

    def check(self, item: AdaptiveGlossaryTermClaim) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveGlossaryTermClaimRequiredNameRule:
    message: str

    def check(self, item: AdaptiveGlossaryTermClaim) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveGlossaryTermClaimRequiredSummaryRule:
    message: str

    def check(self, item: AdaptiveGlossaryTermClaim) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveGlossaryTermClaimValidator:
    """Runs every rule of a adaptive glossary term claim."""

    rules: list[AdaptiveGlossaryTermClaimRule]

    def validate(self, item: AdaptiveGlossaryTermClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveGlossaryTermClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveGlossaryTermClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_glossary_term_claim_validator() -> AdaptiveGlossaryTermClaimValidator:
    return AdaptiveGlossaryTermClaimValidator(
        rules=[AdaptiveGlossaryTermClaimRequiredCodeRule(message="adaptive glossary term claim needs this field"), AdaptiveGlossaryTermClaimRequiredContactEmailRule(message="adaptive glossary term claim needs a value"), AdaptiveGlossaryTermClaimRequiredNameRule(message="adaptive glossary term claim needs a value"), AdaptiveGlossaryTermClaimRequiredSummaryRule(message="adaptive glossary term claim needs an entry")],
    )


class AdaptiveGlossaryTermClaimStep(Protocol):
    """One step of the adaptive glossary term claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveGlossaryTermClaim, value: float) -> float: ...


@dataclass
class RoundingAdaptiveGlossaryTermClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveGlossaryTermClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapAdaptiveGlossaryTermClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveGlossaryTermClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedAdaptiveGlossaryTermClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveGlossaryTermClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentAdaptiveGlossaryTermClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveGlossaryTermClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveGlossaryTermClaimEngine:
    """Runs the adaptive glossary term claim steps in order and keeps a trace of each."""

    steps: list[AdaptiveGlossaryTermClaimStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveGlossaryTermClaim) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveGlossaryTermClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_glossary_term_claim_engine(flags: Registry) -> AdaptiveGlossaryTermClaimEngine:
    return AdaptiveGlossaryTermClaimEngine(
        steps=[RoundingAdaptiveGlossaryTermClaimAdjuster(step=5.0), CapAdaptiveGlossaryTermClaimAdjuster(cap=11149.0), FlaggedAdaptiveGlossaryTermClaimAdjuster(flags=flags, flag="adaptive-glossary-term-claim-primary", percent=3.6), PercentAdaptiveGlossaryTermClaimAdjuster(percent=-11.7)],
        trace=[],
        floor=2.6,
        ceiling=64860.1,
    )


@dataclass
class AdaptiveGlossaryTermClaimView:
    """How screens and exports show a adaptive glossary term claim."""

    code: str
    name_text: str
    amount: str
    discount: str
    summary: str
    contact_email: str
    margin: str
    status_label: str


def to_adaptive_glossary_term_claim_view(item: AdaptiveGlossaryTermClaim) -> AdaptiveGlossaryTermClaimView:
    return AdaptiveGlossaryTermClaimView(
        code=item.code,
        name_text=truncate(item.name, 64),
        amount=format(item.amount, ".2f"),
        discount=format(item.discount, ".2f"),
        summary=item.summary,
        contact_email=item.contact_email,
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_glossary_term_claim_views(
    items: list[AdaptiveGlossaryTermClaim],
) -> list[AdaptiveGlossaryTermClaimView]:
    views: list[AdaptiveGlossaryTermClaimView] = []
    for item in items:
        views.append(to_adaptive_glossary_term_claim_view(item))
    return views


def sum_adaptive_glossary_term_claim_view(view: AdaptiveGlossaryTermClaimView) -> float:
    parsed_amount = float(view.amount)
    parsed_discount = float(view.discount)
    parsed_margin = float(view.margin)
    return parsed_amount + parsed_discount + parsed_margin


@dataclass
class AdaptiveGlossaryTermClaimReport:
    """Totals of adaptive glossary term claims by name."""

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


def build_adaptive_glossary_term_claim_report(
    title: str,
    items: list[AdaptiveGlossaryTermClaim],
    clock: Clock,
) -> AdaptiveGlossaryTermClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveGlossaryTermClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_glossary_term_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75441.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75441.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_adaptive_glossary_term_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-glossary-term-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_glossary_term_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.11
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_capped_domain_claims_for_claim(items: list[CappedDomainClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_adaptive_glossary_term_claims_from_claim(
    items: list[CappedDomainClaim],
) -> list[AdaptiveGlossaryTermClaim]:
    out: list[AdaptiveGlossaryTermClaim] = []
    for item in items:
        derived = new_adaptive_glossary_term_claim(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_adaptive_glossary_term_claim(item: AdaptiveGlossaryTermClaim) -> str:
    return primary_domain_group_bucket(item.projected_volume())
