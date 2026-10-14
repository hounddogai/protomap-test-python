"""Seasonal training run manifests: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class SeasonalTrainingRunManifestStatus(StrEnum):
    """Where a seasonal training run manifest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalTrainingRunManifest:
    """A seasonal training run manifest as the training run team keeps it."""

    code: str
    name: str
    floor_value: float
    discount: float
    ceiling: float
    category: str
    summary: str
    status: SeasonalTrainingRunManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalTrainingRunManifestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalTrainingRunManifestStatus) -> bool:
        match self.status:
            case SeasonalTrainingRunManifestStatus.CREATED:
                match next_:
                    case SeasonalTrainingRunManifestStatus.VALIDATED | SeasonalTrainingRunManifestStatus.PUBLISHED:
                        return True
                return False
            case SeasonalTrainingRunManifestStatus.VALIDATED:
                match next_:
                    case SeasonalTrainingRunManifestStatus.PUBLISHED:
                        return True
                return False
            case SeasonalTrainingRunManifestStatus.PUBLISHED:
                return next_ == SeasonalTrainingRunManifestStatus.RETIRED
        return False

    def move_to(self, next_: SeasonalTrainingRunManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal training run manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_total(self) -> float:
        return round(self.ceiling + self.floor_value, 2)

    def copy(self) -> SeasonalTrainingRunManifest:
        return SeasonalTrainingRunManifest(
            code=self.code,
            name=self.name,
            floor_value=self.floor_value,
            discount=self.discount,
            ceiling=self.ceiling,
            category=self.category,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_seasonal_training_run_manifest(code: str, name: str) -> SeasonalTrainingRunManifest:
    """Starts a seasonal training run manifest in status created."""
    return SeasonalTrainingRunManifest(
        code=code,
        name=name,
        floor_value=0.0,
        discount=0.0,
        ceiling=0.0,
        category="",
        summary="",
        status=SeasonalTrainingRunManifestStatus.CREATED,
    )


class SeasonalTrainingRunManifestRule(Protocol):
    """A rule a seasonal training run manifest must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalTrainingRunManifest) -> list[str]: ...


@dataclass
class SeasonalTrainingRunManifestCeilingRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalTrainingRunManifest) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class SeasonalTrainingRunManifestRequiredCodeRule:
    message: str

    def check(self, item: SeasonalTrainingRunManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalTrainingRunManifestDiscountRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalTrainingRunManifest) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalTrainingRunManifestFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalTrainingRunManifest) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class SeasonalTrainingRunManifestValidator:
    """Runs every rule of a seasonal training run manifest."""

    rules: list[SeasonalTrainingRunManifestRule]

    def validate(self, item: SeasonalTrainingRunManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalTrainingRunManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalTrainingRunManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_training_run_manifest_validator() -> SeasonalTrainingRunManifestValidator:
    return SeasonalTrainingRunManifestValidator(
        rules=[SeasonalTrainingRunManifestCeilingRangeRule(min=5.0, max=1708.4), SeasonalTrainingRunManifestRequiredCodeRule(message="seasonal training run manifest needs a value"), SeasonalTrainingRunManifestDiscountRangeRule(min=1.7, max=3332.4), SeasonalTrainingRunManifestFloorValueRangeRule(min=3.9, max=3075.1)],
    )


class SeasonalTrainingRunManifestFactor(Protocol):
    """One step of the seasonal training run manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalTrainingRunManifest, value: float) -> float: ...


@dataclass
class TieredSeasonalTrainingRunManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalTrainingRunManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapSeasonalTrainingRunManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalTrainingRunManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentSeasonalTrainingRunManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalTrainingRunManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSeasonalTrainingRunManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalTrainingRunManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CategorySeasonalTrainingRunManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: SeasonalTrainingRunManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalTrainingRunManifestEngine:
    """Runs the seasonal training run manifest steps in order and keeps a trace of each."""

    steps: list[SeasonalTrainingRunManifestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalTrainingRunManifest) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[SeasonalTrainingRunManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_training_run_manifest_engine() -> SeasonalTrainingRunManifestEngine:
    return SeasonalTrainingRunManifestEngine(
        steps=[TieredSeasonalTrainingRunManifestAdjuster(bounds=[101.0, 2519.0, 6516.0, 9529.0], rates=[1.05, 0.87, 1.08, 1.17]), CapSeasonalTrainingRunManifestAdjuster(cap=29391.0), PercentSeasonalTrainingRunManifestAdjuster(percent=-6.7), MinimumSeasonalTrainingRunManifestAdjuster(minimum=5.3), CategorySeasonalTrainingRunManifestAdjuster(factors={"south": 1.4, "east": 0.99, "online": 1.13})],
        trace=[],
        floor=3.2,
        ceiling=13499.9,
    )


@dataclass
class SeasonalTrainingRunManifestView:
    """How screens and exports show a seasonal training run manifest."""

    code: str
    name_text: str
    floor_value_text: str
    discount: str
    ceiling: str
    category: str
    summary_text: str
    status_label: str


def to_seasonal_training_run_manifest_view(item: SeasonalTrainingRunManifest) -> SeasonalTrainingRunManifestView:
    return SeasonalTrainingRunManifestView(
        code=truncate(item.code, 80),
        name_text=item.name,
        floor_value_text=format(item.floor_value, ".2f"),
        discount=format(item.discount, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        category=truncate(item.category, 64),
        summary_text=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_training_run_manifest_views(
    items: list[SeasonalTrainingRunManifest],
) -> list[SeasonalTrainingRunManifestView]:
    views: list[SeasonalTrainingRunManifestView] = []
    for item in items:
        views.append(to_seasonal_training_run_manifest_view(item))
    return views


def sum_seasonal_training_run_manifest_view(view: SeasonalTrainingRunManifestView) -> float:
    parsed_floor_value = float(view.floor_value_text)
    parsed_discount = float(view.discount)
    parsed_ceiling = float(view.ceiling)
    return parsed_floor_value + parsed_discount + parsed_ceiling


def normalize_seasonal_training_run_manifest_code(code: str) -> str:
    """Puts a seasonal training run manifest code in its canonical STRM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STRM-"):
        return clean
    return f"STRM-{clean.replace(' ', '-')}"


def seasonal_training_run_manifest_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_seasonal_training_run_manifest(score: float) -> str:
    """Names the band a seasonal training run manifest score falls in."""
    if score < 16.2:
        return "ok"
    if score < 56.1:
        return "watch"
    if score < 83.8:
        return "low"
    if score < 90.1:
        return "elevated"
    return "medium"
