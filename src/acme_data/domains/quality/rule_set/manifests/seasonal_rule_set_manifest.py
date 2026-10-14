"""Seasonal rule set manifests: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.run_target.batched_check_run_target import BatchedCheckRunTarget
from acme_data.domains.quality.check_run.run_target.check_run_forecast import normalize_check_run_forecast_code
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class SeasonalRuleSetManifestStatus(StrEnum):
    """Where a seasonal rule set manifest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalRuleSetManifest:
    """The record of a seasonal rule set manifest and its current status."""

    code: str
    title: str
    currency: str
    margin: float
    batch_size: int
    active: bool
    version: int
    drift: float
    column: str
    locale: str
    status: SeasonalRuleSetManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalRuleSetManifestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalRuleSetManifestStatus) -> bool:
        match self.status:
            case SeasonalRuleSetManifestStatus.REQUESTED:
                match next_:
                    case SeasonalRuleSetManifestStatus.EXPIRED:
                        return True
                return False
            case SeasonalRuleSetManifestStatus.GRANTED:
                return next_ == SeasonalRuleSetManifestStatus.REVOKED or next_ == SeasonalRuleSetManifestStatus.EXPIRED
            case SeasonalRuleSetManifestStatus.REVOKED:
                return next_ == SeasonalRuleSetManifestStatus.EXPIRED
        return False

    def move_to(self, next_: SeasonalRuleSetManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal rule set manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_load(self) -> float:
        return round(self.drift * self.margin, 2)

    def copy(self) -> SeasonalRuleSetManifest:
        return SeasonalRuleSetManifest(
            code=self.code,
            title=self.title,
            currency=self.currency,
            margin=self.margin,
            batch_size=self.batch_size,
            active=self.active,
            version=self.version,
            drift=self.drift,
            column=self.column,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_seasonal_rule_set_manifest(code: str, title: str) -> SeasonalRuleSetManifest:
    """Starts a seasonal rule set manifest in status requested."""
    return SeasonalRuleSetManifest(
        code=code,
        title=title,
        currency="",
        margin=0.0,
        batch_size=0,
        active=False,
        version=0,
        drift=0.0,
        column="",
        locale="",
        status=SeasonalRuleSetManifestStatus.REQUESTED,
    )


class SeasonalRuleSetManifestRule(Protocol):
    """A rule a seasonal rule set manifest must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalRuleSetManifest) -> list[str]: ...


@dataclass
class SeasonalRuleSetManifestRequiredCurrencyRule:
    message: str

    def check(self, item: SeasonalRuleSetManifest) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalRuleSetManifestActiveGuardRule:
    limit: float

    def check(self, item: SeasonalRuleSetManifest) -> list[str]:
        if item.active and item.margin > self.limit:
            return [f"margin {item.margin} exceeds {self.limit} while active"]
        return []


@dataclass
class SeasonalRuleSetManifestRequiredTitleRule:
    message: str

    def check(self, item: SeasonalRuleSetManifest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalRuleSetManifestTitleLengthRule:
    max_length: int

    def check(self, item: SeasonalRuleSetManifest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalRuleSetManifestValidator:
    """Runs every rule of a seasonal rule set manifest."""

    rules: list[SeasonalRuleSetManifestRule]

    def validate(self, item: SeasonalRuleSetManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalRuleSetManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalRuleSetManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_rule_set_manifest_validator() -> SeasonalRuleSetManifestValidator:
    return SeasonalRuleSetManifestValidator(
        rules=[SeasonalRuleSetManifestRequiredCurrencyRule(message="seasonal rule set manifest needs this field"), SeasonalRuleSetManifestActiveGuardRule(limit=2.4), SeasonalRuleSetManifestRequiredTitleRule(message="seasonal rule set manifest needs an entry"), SeasonalRuleSetManifestTitleLengthRule(max_length=64)],
    )


class SeasonalRuleSetManifestModifier(Protocol):
    """One step of the seasonal rule set manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalRuleSetManifest, value: float) -> float: ...


@dataclass
class LocaleSeasonalRuleSetManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: SeasonalRuleSetManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumSeasonalRuleSetManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalRuleSetManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapSeasonalRuleSetManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalRuleSetManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalRuleSetManifestDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: SeasonalRuleSetManifest, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class TieredSeasonalRuleSetManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalRuleSetManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedSeasonalRuleSetManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalRuleSetManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalRuleSetManifestEngine:
    """Runs the seasonal rule set manifest steps in order and keeps a trace of each."""

    steps: list[SeasonalRuleSetManifestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalRuleSetManifest) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[SeasonalRuleSetManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_rule_set_manifest_engine(flags: Registry) -> SeasonalRuleSetManifestEngine:
    return SeasonalRuleSetManifestEngine(
        steps=[LocaleSeasonalRuleSetManifestAdjuster(factors={"east": 1.28, "retail": 1.12, "online": 0.92}), MinimumSeasonalRuleSetManifestAdjuster(minimum=41.4), CapSeasonalRuleSetManifestAdjuster(cap=33527.0), SeasonalRuleSetManifestDriftOffsetAdjuster(weight=0.86), TieredSeasonalRuleSetManifestAdjuster(bounds=[4898.0, 5761.0], rates=[1.02, 1.19]), FlaggedSeasonalRuleSetManifestAdjuster(flags=flags, flag="seasonal-rule-set-manifest-pending", percent=-4.3)],
        trace=[],
        floor=5.0,
        ceiling=80096.0,
    )


def merge_seasonal_rule_set_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_rule_set_manifest_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_seasonal_rule_set_manifest_code(code: str) -> str:
    """Puts a seasonal rule set manifest code in its canonical SRSM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRSM-"):
        return clean
    return f"SRSM-{clean.replace(' ', '-')}"


def seasonal_rule_set_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_batched_check_run_targets_for_manifest(items: list[BatchedCheckRunTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_seasonal_rule_set_manifests_from_target(
    items: list[BatchedCheckRunTarget],
) -> list[SeasonalRuleSetManifest]:
    out: list[SeasonalRuleSetManifest] = []
    for item in items:
        derived = new_seasonal_rule_set_manifest(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_seasonal_rule_set_manifest(item: SeasonalRuleSetManifest) -> str:
    return normalize_check_run_forecast_code(item.code)
