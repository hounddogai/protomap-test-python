"""Legacy variant agreements: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.fallback_variant_manifest.fallback_variant_record import (
    fallback_variant_record_weight,
)
from acme_data.domains.experimentation.variant.fallback_variant_manifest.strict_variant_notice import (
    StrictVariantNotice,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyVariantAgreementStatus(StrEnum):
    """Where a legacy variant agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyVariantAgreement:
    """A legacy variant agreement as the variant team keeps it."""

    code: str
    title: str
    quantity: int
    archived: bool
    category: str
    capacity: int
    locale: str
    tags: list[str]
    region: str
    freshness_hours: int
    unit: str
    status: LegacyVariantAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyVariantAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyVariantAgreementStatus) -> bool:
        match self.status:
            case LegacyVariantAgreementStatus.NEW:
                match next_:
                    case LegacyVariantAgreementStatus.RUNNING | LegacyVariantAgreementStatus.DONE:
                        return True
                return False
            case LegacyVariantAgreementStatus.QUEUED:
                match next_:
                    case LegacyVariantAgreementStatus.RUNNING:
                        return True
                return False
            case LegacyVariantAgreementStatus.RUNNING:
                match next_:
                    case LegacyVariantAgreementStatus.DONE:
                        return True
                return False
            case LegacyVariantAgreementStatus.DONE:
                return next_ == LegacyVariantAgreementStatus.FAILED
        return False

    def move_to(self, next_: LegacyVariantAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy variant agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_exposure(self) -> float:
        return round(float(self.quantity) - float(self.capacity), 2)

    def copy(self) -> LegacyVariantAgreement:
        return LegacyVariantAgreement(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            archived=self.archived,
            category=self.category,
            capacity=self.capacity,
            locale=self.locale,
            tags=self.tags,
            region=self.region,
            freshness_hours=self.freshness_hours,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_legacy_variant_agreement(code: str, title: str) -> LegacyVariantAgreement:
    """Starts a legacy variant agreement in status new."""
    return LegacyVariantAgreement(
        code=code,
        title=title,
        quantity=0,
        archived=False,
        category="",
        capacity=0,
        locale="",
        tags=[],
        region="",
        freshness_hours=0,
        unit="",
        status=LegacyVariantAgreementStatus.NEW,
    )


class LegacyVariantAgreementRule(Protocol):
    """A rule a legacy variant agreement must pass. Check returns its problems, or none."""

    def check(self, item: LegacyVariantAgreement) -> list[str]: ...


@dataclass
class LegacyVariantAgreementArchivedGuardRule:
    limit: int

    def check(self, item: LegacyVariantAgreement) -> list[str]:
        if item.archived and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while archived"]
        return []


@dataclass
class LegacyVariantAgreementCapacityRangeRule:
    min: int
    max: int

    def check(self, item: LegacyVariantAgreement) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class LegacyVariantAgreementRequiredCodeRule:
    message: str

    def check(self, item: LegacyVariantAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyVariantAgreementLocaleLengthRule:
    max_length: int

    def check(self, item: LegacyVariantAgreement) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyVariantAgreementValidator:
    """Runs every rule of a legacy variant agreement."""

    rules: list[LegacyVariantAgreementRule]

    def validate(self, item: LegacyVariantAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyVariantAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyVariantAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_variant_agreement_validator() -> LegacyVariantAgreementValidator:
    return LegacyVariantAgreementValidator(
        rules=[LegacyVariantAgreementArchivedGuardRule(limit=86400), LegacyVariantAgreementCapacityRangeRule(min=16, max=1000), LegacyVariantAgreementRequiredCodeRule(message="legacy variant agreement needs a value"), LegacyVariantAgreementLocaleLengthRule(max_length=16)],
    )


@dataclass
class LegacyVariantAgreementReport:
    """Totals of legacy variant agreements by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_legacy_variant_agreement_report(
    title: str,
    items: list[LegacyVariantAgreement],
    clock: Clock,
) -> LegacyVariantAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LegacyVariantAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_variant_agreement_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def legacy_variant_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81597.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81597.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_legacy_variant_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-variant-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_strict_variant_notices_for_agreement(items: list[StrictVariantNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_legacy_variant_agreements_from_notice(items: list[StrictVariantNotice]) -> list[LegacyVariantAgreement]:
    out: list[LegacyVariantAgreement] = []
    for item in items:
        derived = new_legacy_variant_agreement(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_legacy_variant_agreement(item: LegacyVariantAgreement) -> float:
    return fallback_variant_record_weight(5, True)
