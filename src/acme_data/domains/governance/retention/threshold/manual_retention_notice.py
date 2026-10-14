"""Manual retention notices: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.rule_cycle.default_masking_rule_exception import (
    DefaultMaskingRuleException,
)
from acme_data.domains.governance.masking_rule.rule_cycle.tiered_masking_rule_cycle import (
    tiered_masking_rule_cycle_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualRetentionNoticeStatus(StrEnum):
    """Where a manual retention notice is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualRetentionNotice:
    """A manual retention notice as the retention team keeps it."""

    code: str
    title: str
    external_ref: str
    ceiling: float
    retries: int
    discount: float
    maximum: float
    currency: str
    contact_email: str
    status: ManualRetentionNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualRetentionNoticeStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualRetentionNoticeStatus) -> bool:
        match self.status:
            case ManualRetentionNoticeStatus.REQUESTED:
                match next_:
                    case ManualRetentionNoticeStatus.GRANTED | ManualRetentionNoticeStatus.EXPIRED:
                        return True
                return False
            case ManualRetentionNoticeStatus.GRANTED:
                return next_ == ManualRetentionNoticeStatus.EXPIRED
            case ManualRetentionNoticeStatus.REVOKED:
                match next_:
                    case ManualRetentionNoticeStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualRetentionNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual retention notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual retention notice'} {self.code}"

    def net_value(self) -> float:
        return round(self.ceiling - self.maximum, 2)

    def copy(self) -> ManualRetentionNotice:
        return ManualRetentionNotice(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            ceiling=self.ceiling,
            retries=self.retries,
            discount=self.discount,
            maximum=self.maximum,
            currency=self.currency,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_retention_notice(code: str, title: str) -> ManualRetentionNotice:
    """Starts a manual retention notice in status requested."""
    return ManualRetentionNotice(
        code=code,
        title=title,
        external_ref="",
        ceiling=0.0,
        retries=0,
        discount=0.0,
        maximum=0.0,
        currency="",
        contact_email="",
        status=ManualRetentionNoticeStatus.REQUESTED,
    )


class ManualRetentionNoticeRule(Protocol):
    """A rule a manual retention notice must pass. Check returns its problems, or none."""

    def check(self, item: ManualRetentionNotice) -> list[str]: ...


@dataclass
class ManualRetentionNoticeRetriesRangeRule:
    min: int
    max: int

    def check(self, item: ManualRetentionNotice) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class ManualRetentionNoticeAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualRetentionNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class ManualRetentionNoticeCodePrefixRule:
    prefix: str

    def check(self, item: ManualRetentionNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualRetentionNoticeCurrencyLengthRule:
    max_length: int

    def check(self, item: ManualRetentionNotice) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualRetentionNoticeValidator:
    """Runs every rule of a manual retention notice."""

    rules: list[ManualRetentionNoticeRule]

    def validate(self, item: ManualRetentionNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualRetentionNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualRetentionNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_retention_notice_validator() -> ManualRetentionNoticeValidator:
    return ManualRetentionNoticeValidator(
        rules=[ManualRetentionNoticeRetriesRangeRule(min=32, max=86400), ManualRetentionNoticeAllowedCodeRule(allowed=["fallback"]), ManualRetentionNoticeCodePrefixRule(prefix="REF"), ManualRetentionNoticeCurrencyLengthRule(max_length=86400)],
    )


class ManualRetentionNoticeAdjuster(Protocol):
    """One step of the manual retention notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualRetentionNotice, value: float) -> float: ...


@dataclass
class TieredManualRetentionNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualRetentionNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedManualRetentionNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualRetentionNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleManualRetentionNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ManualRetentionNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualRetentionNoticeDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: ManualRetentionNotice, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class RoundingManualRetentionNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualRetentionNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapManualRetentionNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualRetentionNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualRetentionNoticeEngine:
    """Runs the manual retention notice steps in order and keeps a trace of each."""

    steps: list[ManualRetentionNoticeAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualRetentionNotice) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[ManualRetentionNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_retention_notice_engine(flags: Registry) -> ManualRetentionNoticeEngine:
    return ManualRetentionNoticeEngine(
        steps=[TieredManualRetentionNoticeAdjuster(bounds=[1581.0, 4675.0, 4785.0], rates=[1.08, 0.81, 0.84]), FlaggedManualRetentionNoticeAdjuster(flags=flags, flag="manual-retention-notice-fallback", percent=1.6), TitleManualRetentionNoticeAdjuster(factors={"south": 0.79}), ManualRetentionNoticeDiscountOffsetAdjuster(weight=0.04), RoundingManualRetentionNoticeAdjuster(step=5.0), CapManualRetentionNoticeAdjuster(cap=10260.0)],
        trace=[],
        floor=1.3,
        ceiling=47749.9,
    )


@dataclass
class ManualRetentionNoticeView:
    """How screens and exports show a manual retention notice."""

    code_text: str
    title: str
    external_ref: str
    ceiling_text: str
    retries: str
    discount: str
    maximum: str
    currency: str
    contact_email: str
    status_label: str


def to_manual_retention_notice_view(item: ManualRetentionNotice) -> ManualRetentionNoticeView:
    return ManualRetentionNoticeView(
        code_text=item.code,
        title=item.title,
        external_ref=item.external_ref,
        ceiling_text=format(item.ceiling, ".2f"),
        retries=str(item.retries),
        discount=format(item.discount, ".2f"),
        maximum=format(item.maximum, ".2f"),
        currency=item.currency,
        contact_email=truncate(item.contact_email, 64),
        status_label=f"{item.status}".upper(),
    )


def to_manual_retention_notice_views(items: list[ManualRetentionNotice]) -> list[ManualRetentionNoticeView]:
    views: list[ManualRetentionNoticeView] = []
    for item in items:
        views.append(to_manual_retention_notice_view(item))
    return views


def sum_manual_retention_notice_view(view: ManualRetentionNoticeView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_retries = int(view.retries)
    parsed_discount = float(view.discount)
    return parsed_ceiling + float(parsed_retries) + parsed_discount


@dataclass
class ManualRetentionNoticeReport:
    """Totals of manual retention notices by title."""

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


def build_manual_retention_notice_report(
    title: str,
    items: list[ManualRetentionNotice],
    clock: Clock,
) -> ManualRetentionNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualRetentionNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_retention_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def classify_manual_retention_notice(score: float) -> str:
    """Names the band a manual retention notice score falls in."""
    if score < 19.9:
        return "elevated"
    if score < 90.3:
        return "watch"
    return "medium"


def manual_retention_notice_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_manual_retention_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_default_masking_rule_exceptions_for_notice(
    items: list[DefaultMaskingRuleException],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_manual_retention_notices_from_exception(
    items: list[DefaultMaskingRuleException],
) -> list[ManualRetentionNotice]:
    out: list[ManualRetentionNotice] = []
    for item in items:
        derived = new_manual_retention_notice(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def compute_manual_retention_notice(item: ManualRetentionNotice) -> float:
    return tiered_masking_rule_cycle_weight(4, True)
