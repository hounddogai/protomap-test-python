"""Seasonal consent baselines: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.request.adaptive_consent_window import AdaptiveConsentWindow
from acme_data.domains.governance.consent.request.legacy_consent_notice import legacy_consent_notice_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalConsentBaselineStatus(StrEnum):
    """Where a seasonal consent baseline is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalConsentBaseline:
    """A seasonal consent baseline as the consent team keeps it."""

    code: str
    label: str
    sequence: int
    capacity: int
    attributes: dict[str, str]
    archived: bool
    maximum: float
    schema_version: int
    drift: float
    status: SeasonalConsentBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalConsentBaselineStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalConsentBaselineStatus) -> bool:
        match self.status:
            case SeasonalConsentBaselineStatus.IDLE:
                return next_ == SeasonalConsentBaselineStatus.WARMING or next_ == SeasonalConsentBaselineStatus.DRAINING
            case SeasonalConsentBaselineStatus.WARMING:
                match next_:
                    case SeasonalConsentBaselineStatus.READY | SeasonalConsentBaselineStatus.STOPPED:
                        return True
                return False
            case SeasonalConsentBaselineStatus.READY:
                return next_ == SeasonalConsentBaselineStatus.DRAINING
            case SeasonalConsentBaselineStatus.DRAINING:
                match next_:
                    case SeasonalConsentBaselineStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalConsentBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal consent baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_exposure(self) -> float:
        return round(self.maximum * float(self.schema_version), 2)

    def copy(self) -> SeasonalConsentBaseline:
        return SeasonalConsentBaseline(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            capacity=self.capacity,
            attributes=self.attributes,
            archived=self.archived,
            maximum=self.maximum,
            schema_version=self.schema_version,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_consent_baseline(code: str, label: str) -> SeasonalConsentBaseline:
    """Starts a seasonal consent baseline in status idle."""
    return SeasonalConsentBaseline(
        code=code,
        label=label,
        sequence=0,
        capacity=0,
        attributes={},
        archived=False,
        maximum=0.0,
        schema_version=0,
        drift=0.0,
        status=SeasonalConsentBaselineStatus.IDLE,
    )


class SeasonalConsentBaselineRule(Protocol):
    """A rule a seasonal consent baseline must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalConsentBaseline) -> list[str]: ...


@dataclass
class SeasonalConsentBaselineArchivedGuardRule:
    limit: int

    def check(self, item: SeasonalConsentBaseline) -> list[str]:
        if item.archived and item.sequence > self.limit:
            return [f"sequence {item.sequence} exceeds {self.limit} while archived"]
        return []


@dataclass
class SeasonalConsentBaselineAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalConsentBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class SeasonalConsentBaselineSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalConsentBaseline) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalConsentBaselineLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalConsentBaseline) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalConsentBaselineCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalConsentBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalConsentBaselineValidator:
    """Runs every rule of a seasonal consent baseline."""

    rules: list[SeasonalConsentBaselineRule]

    def validate(self, item: SeasonalConsentBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalConsentBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalConsentBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_consent_baseline_validator() -> SeasonalConsentBaselineValidator:
    return SeasonalConsentBaselineValidator(
        rules=[SeasonalConsentBaselineArchivedGuardRule(limit=3600), SeasonalConsentBaselineAllowedCodeRule(allowed=["pending", "pending"]), SeasonalConsentBaselineSchemaVersionRangeRule(min=1000, max=3600), SeasonalConsentBaselineLabelLengthRule(max_length=16), SeasonalConsentBaselineCodePrefixRule(prefix="X")],
    )


class SeasonalConsentBaselineModifier(Protocol):
    """One step of the seasonal consent baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalConsentBaseline, value: float) -> float: ...


@dataclass
class FlaggedSeasonalConsentBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalConsentBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSeasonalConsentBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalConsentBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelSeasonalConsentBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SeasonalConsentBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalConsentBaselineEngine:
    """Runs the seasonal consent baseline steps in order and keeps a trace of each."""

    steps: list[SeasonalConsentBaselineModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalConsentBaseline) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalConsentBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_consent_baseline_engine(flags: Registry) -> SeasonalConsentBaselineEngine:
    return SeasonalConsentBaselineEngine(
        steps=[FlaggedSeasonalConsentBaselineAdjuster(flags=flags, flag="seasonal-consent-baseline-tiered", percent=-4.2), MinimumSeasonalConsentBaselineAdjuster(minimum=17.3), LabelSeasonalConsentBaselineAdjuster(factors={"west": 0.87, "north": 1.27, "retail": 0.93})],
        trace=[],
        floor=1.0,
        ceiling=42015.4,
    )


@dataclass
class SeasonalConsentBaselineReport:
    """Totals of seasonal consent baselines by label."""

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


def build_seasonal_consent_baseline_report(
    title: str,
    items: list[SeasonalConsentBaseline],
    clock: Clock,
) -> SeasonalConsentBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalConsentBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_seasonal_consent_baseline(score: float) -> str:
    """Names the band a seasonal consent baseline score falls in."""
    if score < 4.5:
        return "minimal"
    if score < 13.0:
        return "ok"
    if score < 42.8:
        return "high"
    return "elevated"


def seasonal_consent_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_consent_baseline_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_seasonal_consent_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_adaptive_consent_windows_for_baseline(items: list[AdaptiveConsentWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_seasonal_consent_baselines_from_window(
    items: list[AdaptiveConsentWindow],
) -> list[SeasonalConsentBaseline]:
    out: list[SeasonalConsentBaseline] = []
    for item in items:
        derived = new_seasonal_consent_baseline(item.code + "-draft", item.label())
        out.append(derived)
    return out


def balance_seasonal_consent_baseline(item: SeasonalConsentBaseline) -> str:
    return legacy_consent_notice_bucket(item.effective_exposure())
