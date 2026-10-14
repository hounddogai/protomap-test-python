"""Exposure manifests: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExposureManifestStatus(StrEnum):
    """Where a exposure manifest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ExposureManifest:
    """A exposure manifest as the exposure team keeps it."""

    code: str
    name: str
    approved: bool
    weight: float
    null_ratio: float
    schema_version: int
    sample_rate: float
    currency: str
    region: str
    created_at: int
    source: str
    status: ExposureManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureManifestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ExposureManifestStatus) -> bool:
        match self.status:
            case ExposureManifestStatus.REQUESTED:
                return next_ == ExposureManifestStatus.GRANTED or next_ == ExposureManifestStatus.EXPIRED
            case ExposureManifestStatus.GRANTED:
                match next_:
                    case ExposureManifestStatus.REVOKED | ExposureManifestStatus.EXPIRED:
                        return True
                return False
            case ExposureManifestStatus.REVOKED:
                match next_:
                    case ExposureManifestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ExposureManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_load(self) -> float:
        return round(self.weight + self.null_ratio, 2)

    def copy(self) -> ExposureManifest:
        return ExposureManifest(
            code=self.code,
            name=self.name,
            approved=self.approved,
            weight=self.weight,
            null_ratio=self.null_ratio,
            schema_version=self.schema_version,
            sample_rate=self.sample_rate,
            currency=self.currency,
            region=self.region,
            created_at=self.created_at,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_exposure_manifest(code: str, name: str) -> ExposureManifest:
    """Starts a exposure manifest in status requested."""
    return ExposureManifest(
        code=code,
        name=name,
        approved=False,
        weight=0.0,
        null_ratio=0.0,
        schema_version=0,
        sample_rate=0.0,
        currency="",
        region="",
        created_at=0,
        source="",
        status=ExposureManifestStatus.REQUESTED,
    )


class ExposureManifestRule(Protocol):
    """A rule a exposure manifest must pass. Check returns its problems, or none."""

    def check(self, item: ExposureManifest) -> list[str]: ...


@dataclass
class ExposureManifestSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ExposureManifest) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExposureManifestRequiredCurrencyRule:
    message: str

    def check(self, item: ExposureManifest) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureManifestCurrencyLengthRule:
    max_length: int

    def check(self, item: ExposureManifest) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureManifestWeightRangeRule:
    min: float
    max: float

    def check(self, item: ExposureManifest) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class ExposureManifestSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: ExposureManifest) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class ExposureManifestValidator:
    """Runs every rule of a exposure manifest."""

    rules: list[ExposureManifestRule]

    def validate(self, item: ExposureManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExposureManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_manifest_validator() -> ExposureManifestValidator:
    return ExposureManifestValidator(
        rules=[ExposureManifestSampleRateRangeRule(min=9.0, max=3240.4), ExposureManifestRequiredCurrencyRule(message="exposure manifest needs an entry"), ExposureManifestCurrencyLengthRule(max_length=16), ExposureManifestWeightRangeRule(min=1.3, max=4029.9), ExposureManifestSchemaVersionRangeRule(min=64, max=120)],
    )


class ExposureManifestModifier(Protocol):
    """One step of the exposure manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureManifest, value: float) -> float: ...


@dataclass
class RegionExposureManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ExposureManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumExposureManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExposureManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentExposureManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExposureManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapExposureManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExposureManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredExposureManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExposureManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ExposureManifestWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: ExposureManifest, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class ExposureManifestEngine:
    """Runs the exposure manifest steps in order and keeps a trace of each."""

    steps: list[ExposureManifestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExposureManifest) -> float:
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

    def evaluate_all(self, items: list[ExposureManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_exposure_manifest_engine() -> ExposureManifestEngine:
    return ExposureManifestEngine(
        steps=[RegionExposureManifestAdjuster(factors={"retail": 1.39}), MinimumExposureManifestAdjuster(minimum=27.0), PercentExposureManifestAdjuster(percent=0.1), CapExposureManifestAdjuster(cap=32498.0), TieredExposureManifestAdjuster(bounds=[4032.0, 4162.0, 8066.0], rates=[0.9, 1.09, 1.07]), ExposureManifestWeightOffsetAdjuster(weight=0.97)],
        trace=[],
        floor=4.6,
        ceiling=86445.5,
    )


@dataclass
class ExposureManifestView:
    """How screens and exports show a exposure manifest."""

    code_text: str
    name_text: str
    approved: str
    weight_text: str
    null_ratio: str
    schema_version_text: str
    sample_rate: str
    currency: str
    region_text: str
    created_at: str
    source: str
    status_label: str


def to_exposure_manifest_view(item: ExposureManifest) -> ExposureManifestView:
    return ExposureManifestView(
        code_text=truncate(item.code, 120),
        name_text=item.name,
        approved=f"{item.approved}",
        weight_text=format(item.weight, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        schema_version_text=str(item.schema_version),
        sample_rate=format(item.sample_rate, ".2f"),
        currency=item.currency,
        region_text=item.region,
        created_at=str(item.created_at),
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_exposure_manifest_views(items: list[ExposureManifest]) -> list[ExposureManifestView]:
    views: list[ExposureManifestView] = []
    for item in items:
        views.append(to_exposure_manifest_view(item))
    return views


def sum_exposure_manifest_view(view: ExposureManifestView) -> float:
    parsed_weight = float(view.weight_text)
    parsed_null_ratio = float(view.null_ratio)
    parsed_schema_version = int(view.schema_version_text)
    return parsed_weight + parsed_null_ratio + float(parsed_schema_version)


@dataclass
class ExposureManifestReport:
    """Totals of exposure manifests by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_exposure_manifest_report(
    title: str,
    items: list[ExposureManifest],
    clock: Clock,
) -> ExposureManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return ExposureManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_exposure_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("exposure-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_exposure_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
