"""Lenient tag policy rules: the record, its reports, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.catalogops.domain.domain_checkpoint.legacy_domain_forecast import (
    LegacyDomainForecast,
    legacy_domain_forecast_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientTagPolicyRuleStatus(StrEnum):
    """Where a lenient tag policy rule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientTagPolicyRule:
    """The record of a lenient tag policy rule and its current status."""

    code: str
    label: str
    model_id: str
    expires_at: int
    discount: float
    updated_at: int
    owner_team: str
    amount: float
    revision: int
    status: LenientTagPolicyRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientTagPolicyRuleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientTagPolicyRuleStatus) -> bool:
        match self.status:
            case LenientTagPolicyRuleStatus.CREATED:
                match next_:
                    case LenientTagPolicyRuleStatus.PUBLISHED | LenientTagPolicyRuleStatus.RETIRED:
                        return True
                return False
            case LenientTagPolicyRuleStatus.VALIDATED:
                match next_:
                    case LenientTagPolicyRuleStatus.PUBLISHED | LenientTagPolicyRuleStatus.RETIRED:
                        return True
                return False
            case LenientTagPolicyRuleStatus.PUBLISHED:
                return next_ == LenientTagPolicyRuleStatus.RETIRED
        return False

    def move_to(self, next_: LenientTagPolicyRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient tag policy rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{'lenient tag policy rule'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.revision) + self.amount, 2)

    def copy(self) -> LenientTagPolicyRule:
        return LenientTagPolicyRule(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            expires_at=self.expires_at,
            discount=self.discount,
            updated_at=self.updated_at,
            owner_team=self.owner_team,
            amount=self.amount,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_lenient_tag_policy_rule(code: str, label: str) -> LenientTagPolicyRule:
    """Starts a lenient tag policy rule in status created."""
    return LenientTagPolicyRule(
        code=code,
        label=label,
        model_id="",
        expires_at=0,
        discount=0.0,
        updated_at=0,
        owner_team="",
        amount=0.0,
        revision=0,
        status=LenientTagPolicyRuleStatus.CREATED,
    )


@dataclass
class LenientTagPolicyRuleReport:
    """Totals of lenient tag policy rules by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_lenient_tag_policy_rule_report(
    title: str,
    items: list[LenientTagPolicyRule],
    clock: Clock,
) -> LenientTagPolicyRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return LenientTagPolicyRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_lenient_tag_policy_rule(score: float) -> str:
    """Names the band a lenient tag policy rule score falls in."""
    if score < 17.7:
        return "medium"
    if score < 62.5:
        return "high"
    if score < 70.4:
        return "watch"
    if score < 77.6:
        return "ok"
    return "minimal"


def lenient_tag_policy_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84253.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84253.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_lenient_tag_policy_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_legacy_domain_forecasts_for_rule(items: list[LegacyDomainForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_lenient_tag_policy_rules_from_forecast(items: list[LegacyDomainForecast]) -> list[LenientTagPolicyRule]:
    out: list[LenientTagPolicyRule] = []
    for item in items:
        derived = new_lenient_tag_policy_rule(item.code + "-draft", item.label())
        out.append(derived)
    return out


def split_lenient_tag_policy_rule(item: LenientTagPolicyRule) -> float:
    return legacy_domain_forecast_weight(5, True)
