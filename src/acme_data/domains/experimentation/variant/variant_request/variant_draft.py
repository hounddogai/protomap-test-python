"""Variant drafts: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class VariantDraftStatus(StrEnum):
    """Where a variant draft is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class VariantDraft:
    """One variant draft, with what the planners need to act on it."""

    code: str
    label: str
    created_at: int
    tags: list[str]
    discount: float
    maximum: float
    partition: str
    ends_at: int
    watermark: int
    status: VariantDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantDraftStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: VariantDraftStatus) -> bool:
        match self.status:
            case VariantDraftStatus.CREATED:
                return next_ == VariantDraftStatus.PUBLISHED or next_ == VariantDraftStatus.RETIRED
            case VariantDraftStatus.VALIDATED:
                return next_ == VariantDraftStatus.PUBLISHED
            case VariantDraftStatus.PUBLISHED:
                match next_:
                    case VariantDraftStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: VariantDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'variant draft'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_exposure(self) -> float:
        return round(self.discount + float(self.created_at), 2)

    def copy(self) -> VariantDraft:
        return VariantDraft(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            tags=self.tags,
            discount=self.discount,
            maximum=self.maximum,
            partition=self.partition,
            ends_at=self.ends_at,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_variant_draft(code: str, label: str) -> VariantDraft:
    """Starts a variant draft in status created."""
    return VariantDraft(
        code=code,
        label=label,
        created_at=0,
        tags=[],
        discount=0.0,
        maximum=0.0,
        partition="",
        ends_at=0,
        watermark=0,
        status=VariantDraftStatus.CREATED,
    )


class VariantDraftRule(Protocol):
    """A rule a variant draft must pass. Check returns its problems, or none."""

    def check(self, item: VariantDraft) -> list[str]: ...


@dataclass
class VariantDraftRequiredCodeRule:
    message: str

    def check(self, item: VariantDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantDraftPartitionLengthRule:
    max_length: int

    def check(self, item: VariantDraft) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantDraftAllowedCodeRule:
    allowed: list[str]

    def check(self, item: VariantDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class VariantDraftDiscountRangeRule:
    min: float
    max: float

    def check(self, item: VariantDraft) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class VariantDraftRequiredPartitionRule:
    message: str

    def check(self, item: VariantDraft) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantDraftValidator:
    """Runs every rule of a variant draft."""

    rules: list[VariantDraftRule]

    def validate(self, item: VariantDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: VariantDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_draft_validator() -> VariantDraftValidator:
    return VariantDraftValidator(
        rules=[VariantDraftRequiredCodeRule(message="variant draft needs this field"), VariantDraftPartitionLengthRule(max_length=32), VariantDraftAllowedCodeRule(allowed=[]), VariantDraftDiscountRangeRule(min=2.0, max=4107.5), VariantDraftRequiredPartitionRule(message="variant draft needs this field")],
    )


class VariantDraftAdjuster(Protocol):
    """One step of the variant draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantDraft, value: float) -> float: ...


@dataclass
class CapVariantDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: VariantDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedVariantDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: VariantDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredVariantDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: VariantDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelVariantDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: VariantDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingVariantDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: VariantDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class VariantDraftEngine:
    """Runs the variant draft steps in order and keeps a trace of each."""

    steps: list[VariantDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: VariantDraft) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[VariantDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_variant_draft_engine(flags: Registry) -> VariantDraftEngine:
    return VariantDraftEngine(
        steps=[CapVariantDraftAdjuster(cap=25034.0), FlaggedVariantDraftAdjuster(flags=flags, flag="variant-draft-rolling", percent=-8.6), TieredVariantDraftAdjuster(bounds=[625.0, 8105.0, 8274.0], rates=[1.12, 1.06, 1.03]), LabelVariantDraftAdjuster(factors={"east": 1.31}), RoundingVariantDraftAdjuster(step=1.0)],
        trace=[],
        floor=1.4,
        ceiling=22513.9,
    )


@dataclass
class VariantDraftView:
    """How screens and exports show a variant draft."""

    code: str
    label: str
    created_at: str
    discount: str
    maximum: str
    partition: str
    ends_at: str
    watermark_text: str
    status_label: str


def to_variant_draft_view(item: VariantDraft) -> VariantDraftView:
    return VariantDraftView(
        code=item.code,
        label=item.label,
        created_at=str(item.created_at),
        discount=format(item.discount, ".2f"),
        maximum=format(item.maximum, ".2f"),
        partition=item.partition,
        ends_at=str(item.ends_at),
        watermark_text=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_variant_draft_views(items: list[VariantDraft]) -> list[VariantDraftView]:
    views: list[VariantDraftView] = []
    for item in items:
        views.append(to_variant_draft_view(item))
    return views


def sum_variant_draft_view(view: VariantDraftView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_discount = float(view.discount)
    parsed_maximum = float(view.maximum)
    return float(parsed_created_at) + parsed_discount + parsed_maximum


@dataclass
class VariantDraftReport:
    """Totals of variant drafts by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_variant_draft_report(title: str, items: list[VariantDraft], clock: Clock) -> VariantDraftReport:
    groups: dict[str, list[VariantDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[VariantDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return VariantDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_variant_draft(score: float) -> str:
    """Names the band a variant draft score falls in."""
    if score < 58.0:
        return "high"
    if score < 95.9:
        return "ok"
    return "watch"


def variant_draft_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_variant_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("variant-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
