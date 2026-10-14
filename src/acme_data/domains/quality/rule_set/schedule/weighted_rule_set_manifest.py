"""Weighted rule set manifests: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedRuleSetManifestStatus(StrEnum):
    """Where a weighted rule set manifest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedRuleSetManifest:
    """The record of a weighted rule set manifest and its current status."""

    code: str
    title: str
    threshold: float
    expires_at: int
    checksum: str
    version: int
    margin: float
    amount: float
    currency: str
    maximum: float
    freshness_hours: int
    status: WeightedRuleSetManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedRuleSetManifestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedRuleSetManifestStatus) -> bool:
        match self.status:
            case WeightedRuleSetManifestStatus.PROPOSED:
                match next_:
                    case WeightedRuleSetManifestStatus.REJECTED | WeightedRuleSetManifestStatus.WITHDRAWN:
                        return True
                return False
            case WeightedRuleSetManifestStatus.APPROVED:
                return next_ == WeightedRuleSetManifestStatus.WITHDRAWN
            case WeightedRuleSetManifestStatus.REJECTED:
                match next_:
                    case WeightedRuleSetManifestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedRuleSetManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted rule set manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_volume(self) -> float:
        return round(float(self.freshness_hours) * float(self.version), 2)

    def copy(self) -> WeightedRuleSetManifest:
        return WeightedRuleSetManifest(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            expires_at=self.expires_at,
            checksum=self.checksum,
            version=self.version,
            margin=self.margin,
            amount=self.amount,
            currency=self.currency,
            maximum=self.maximum,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_rule_set_manifest(code: str, title: str) -> WeightedRuleSetManifest:
    """Starts a weighted rule set manifest in status proposed."""
    return WeightedRuleSetManifest(
        code=code,
        title=title,
        threshold=0.0,
        expires_at=0,
        checksum="",
        version=0,
        margin=0.0,
        amount=0.0,
        currency="",
        maximum=0.0,
        freshness_hours=0,
        status=WeightedRuleSetManifestStatus.PROPOSED,
    )


class WeightedRuleSetManifestRule(Protocol):
    """A rule a weighted rule set manifest must pass. Check returns its problems, or none."""

    def check(self, item: WeightedRuleSetManifest) -> list[str]: ...


@dataclass
class WeightedRuleSetManifestCodePrefixRule:
    prefix: str

    def check(self, item: WeightedRuleSetManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedRuleSetManifestRequiredTitleRule:
    message: str

    def check(self, item: WeightedRuleSetManifest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedRuleSetManifestAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: WeightedRuleSetManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is inconsistent"]
        return []


@dataclass
class WeightedRuleSetManifestValidator:
    """Runs every rule of a weighted rule set manifest."""

    rules: list[WeightedRuleSetManifestRule]

    def validate(self, item: WeightedRuleSetManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedRuleSetManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedRuleSetManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_rule_set_manifest_validator() -> WeightedRuleSetManifestValidator:
    return WeightedRuleSetManifestValidator(
        rules=[WeightedRuleSetManifestCodePrefixRule(prefix="REF"), WeightedRuleSetManifestRequiredTitleRule(message="weighted rule set manifest needs this field"), WeightedRuleSetManifestAllowedCurrencyRule(allowed=["global", "pending"])],
    )


class WeightedRuleSetManifestAdjuster(Protocol):
    """One step of the weighted rule set manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedRuleSetManifest, value: float) -> float: ...


@dataclass
class CapWeightedRuleSetManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedRuleSetManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentWeightedRuleSetManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedRuleSetManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWeightedRuleSetManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedRuleSetManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedWeightedRuleSetManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedRuleSetManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedRuleSetManifestMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: WeightedRuleSetManifest, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class RoundingWeightedRuleSetManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedRuleSetManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedRuleSetManifestEngine:
    """Runs the weighted rule set manifest steps in order and keeps a trace of each."""

    steps: list[WeightedRuleSetManifestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedRuleSetManifest) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[WeightedRuleSetManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_rule_set_manifest_engine(flags: Registry) -> WeightedRuleSetManifestEngine:
    return WeightedRuleSetManifestEngine(
        steps=[CapWeightedRuleSetManifestAdjuster(cap=44627.0), PercentWeightedRuleSetManifestAdjuster(percent=7.8), TieredWeightedRuleSetManifestAdjuster(bounds=[2926.0, 7913.0, 8737.0, 9559.0], rates=[0.8, 0.96, 1.01, 1.01]), FlaggedWeightedRuleSetManifestAdjuster(flags=flags, flag="weighted-rule-set-manifest-seasonal", percent=7.2), WeightedRuleSetManifestMarginOffsetAdjuster(weight=0.42), RoundingWeightedRuleSetManifestAdjuster(step=0.5)],
        trace=[],
        floor=1.0,
        ceiling=5476.2,
    )


@dataclass
class WeightedRuleSetManifestView:
    """How screens and exports show a weighted rule set manifest."""

    code: str
    title: str
    threshold_text: str
    expires_at: str
    checksum_text: str
    version: str
    margin: str
    amount_text: str
    currency_text: str
    maximum: str
    freshness_hours: str
    status_label: str


def to_weighted_rule_set_manifest_view(item: WeightedRuleSetManifest) -> WeightedRuleSetManifestView:
    return WeightedRuleSetManifestView(
        code=item.code,
        title=truncate(item.title, 40),
        threshold_text=format(item.threshold, ".2f"),
        expires_at=str(item.expires_at),
        checksum_text=item.checksum,
        version=str(item.version),
        margin=format(item.margin, ".2f"),
        amount_text=format(item.amount, ".2f"),
        currency_text=item.currency,
        maximum=format(item.maximum, ".2f"),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_rule_set_manifest_views(items: list[WeightedRuleSetManifest]) -> list[WeightedRuleSetManifestView]:
    views: list[WeightedRuleSetManifestView] = []
    for item in items:
        views.append(to_weighted_rule_set_manifest_view(item))
    return views


def sum_weighted_rule_set_manifest_view(view: WeightedRuleSetManifestView) -> float:
    parsed_threshold = float(view.threshold_text)
    parsed_expires_at = int(view.expires_at)
    parsed_version = int(view.version)
    return parsed_threshold + float(parsed_expires_at) + float(parsed_version)


@dataclass
class WeightedRuleSetManifestReport:
    """Totals of weighted rule set manifests by title."""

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


def build_weighted_rule_set_manifest_report(
    title: str,
    items: list[WeightedRuleSetManifest],
    clock: Clock,
) -> WeightedRuleSetManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return WeightedRuleSetManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_weighted_rule_set_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_weighted_rule_set_manifest(score: float) -> str:
    """Names the band a weighted rule set manifest score falls in."""
    if score < 30.6:
        return "critical"
    if score < 77.5:
        return "low"
    if score < 97.0:
        return "high"
    return "watch"
