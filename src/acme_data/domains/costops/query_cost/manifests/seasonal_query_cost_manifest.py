"""Seasonal query cost manifests: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.summary.capped_budget_entry import CappedBudgetEntry
from acme_data.domains.costops.budget.summary.lenient_budget_rule import lenient_budget_rule_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalQueryCostManifestStatus(StrEnum):
    """Where a seasonal query cost manifest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalQueryCostManifest:
    """A seasonal query cost manifest. Its code is unique within a tenant."""

    code: str
    label: str
    channel: str
    currency: str
    summary: str
    sample_rate: float
    status: SeasonalQueryCostManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalQueryCostManifestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalQueryCostManifestStatus) -> bool:
        match self.status:
            case SeasonalQueryCostManifestStatus.PROPOSED:
                return next_ == SeasonalQueryCostManifestStatus.REJECTED or next_ == SeasonalQueryCostManifestStatus.WITHDRAWN
            case SeasonalQueryCostManifestStatus.APPROVED:
                return next_ == SeasonalQueryCostManifestStatus.WITHDRAWN
            case SeasonalQueryCostManifestStatus.REJECTED:
                match next_:
                    case SeasonalQueryCostManifestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalQueryCostManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal query cost manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> SeasonalQueryCostManifest:
        return SeasonalQueryCostManifest(
            code=self.code,
            label=self.label,
            channel=self.channel,
            currency=self.currency,
            summary=self.summary,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_seasonal_query_cost_manifest(code: str, label: str) -> SeasonalQueryCostManifest:
    """Starts a seasonal query cost manifest in status proposed."""
    return SeasonalQueryCostManifest(
        code=code,
        label=label,
        channel="",
        currency="",
        summary="",
        sample_rate=0.0,
        status=SeasonalQueryCostManifestStatus.PROPOSED,
    )


class SeasonalQueryCostManifestRule(Protocol):
    """A rule a seasonal query cost manifest must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalQueryCostManifest) -> list[str]: ...


@dataclass
class SeasonalQueryCostManifestCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalQueryCostManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalQueryCostManifestRequiredLabelRule:
    message: str

    def check(self, item: SeasonalQueryCostManifest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalQueryCostManifestRequiredCodeRule:
    message: str

    def check(self, item: SeasonalQueryCostManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalQueryCostManifestCurrencyLengthRule:
    max_length: int

    def check(self, item: SeasonalQueryCostManifest) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalQueryCostManifestCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalQueryCostManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalQueryCostManifestRequiredChannelRule:
    message: str

    def check(self, item: SeasonalQueryCostManifest) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalQueryCostManifestValidator:
    """Runs every rule of a seasonal query cost manifest."""

    rules: list[SeasonalQueryCostManifestRule]

    def validate(self, item: SeasonalQueryCostManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalQueryCostManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalQueryCostManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_query_cost_manifest_validator() -> SeasonalQueryCostManifestValidator:
    return SeasonalQueryCostManifestValidator(
        rules=[SeasonalQueryCostManifestCodePrefixRule(prefix="REF"), SeasonalQueryCostManifestRequiredLabelRule(message="seasonal query cost manifest needs this field"), SeasonalQueryCostManifestRequiredCodeRule(message="seasonal query cost manifest needs a value"), SeasonalQueryCostManifestCurrencyLengthRule(max_length=255), SeasonalQueryCostManifestCodeLengthRule(max_length=80), SeasonalQueryCostManifestRequiredChannelRule(message="seasonal query cost manifest needs a value")],
    )


@dataclass
class SeasonalQueryCostManifestReport:
    """Totals of seasonal query cost manifests by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_seasonal_query_cost_manifest_report(
    title: str,
    items: list[SeasonalQueryCostManifest],
    clock: Clock,
) -> SeasonalQueryCostManifestReport:
    groups: dict[str, list[SeasonalQueryCostManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalQueryCostManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return SeasonalQueryCostManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_query_cost_manifest_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_seasonal_query_cost_manifest_code(code: str) -> str:
    """Puts a seasonal query cost manifest code in its canonical SQCM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SQCM-"):
        return clean
    return f"SQCM-{clean.replace(' ', '-')}"


def summarize_capped_budget_entries_for_manifest(items: list[CappedBudgetEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_seasonal_query_cost_manifests_from_entry(
    items: list[CappedBudgetEntry],
) -> list[SeasonalQueryCostManifest]:
    out: list[SeasonalQueryCostManifest] = []
    for item in items:
        derived = new_seasonal_query_cost_manifest(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def derive_seasonal_query_cost_manifest(item: SeasonalQueryCostManifest) -> str:
    return lenient_budget_rule_bucket(item.measured_value())
