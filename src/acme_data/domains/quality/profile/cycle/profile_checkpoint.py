"""Profile checkpoints: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ProfileCheckpointStatus(StrEnum):
    """Where a profile checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ProfileCheckpoint:
    """One profile checkpoint, with what the planners need to act on it."""

    code: str
    title: str
    feature_name: str
    quantity: int
    version: int
    active: bool
    drift: float
    description: str
    contact_email: str
    phone: str
    cost: float
    status: ProfileCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ProfileCheckpointStatus) -> bool:
        match self.status:
            case ProfileCheckpointStatus.DRAFT:
                return next_ == ProfileCheckpointStatus.CLOSED
            case ProfileCheckpointStatus.PENDING:
                match next_:
                    case ProfileCheckpointStatus.SUSPENDED:
                        return True
                return False
            case ProfileCheckpointStatus.ACTIVE:
                match next_:
                    case ProfileCheckpointStatus.SUSPENDED:
                        return True
                return False
            case ProfileCheckpointStatus.SUSPENDED:
                return next_ == ProfileCheckpointStatus.CLOSED
        return False

    def move_to(self, next_: ProfileCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_exposure(self) -> float:
        return round(self.drift + float(self.version), 2)

    def copy(self) -> ProfileCheckpoint:
        return ProfileCheckpoint(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            quantity=self.quantity,
            version=self.version,
            active=self.active,
            drift=self.drift,
            description=self.description,
            contact_email=self.contact_email,
            phone=self.phone,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_profile_checkpoint(code: str, title: str) -> ProfileCheckpoint:
    """Starts a profile checkpoint in status draft."""
    return ProfileCheckpoint(
        code=code,
        title=title,
        feature_name="",
        quantity=0,
        version=0,
        active=False,
        drift=0.0,
        description="",
        contact_email="",
        phone="",
        cost=0.0,
        status=ProfileCheckpointStatus.DRAFT,
    )


class ProfileCheckpointRule(Protocol):
    """A rule a profile checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: ProfileCheckpoint) -> list[str]: ...


@dataclass
class ProfileCheckpointRequiredCodeRule:
    message: str

    def check(self, item: ProfileCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileCheckpointFeatureNameLengthRule:
    max_length: int

    def check(self, item: ProfileCheckpoint) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileCheckpointAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: ProfileCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is not allowed"]
        return []


@dataclass
class ProfileCheckpointActiveGuardRule:
    limit: int

    def check(self, item: ProfileCheckpoint) -> list[str]:
        if item.active and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while active"]
        return []


@dataclass
class ProfileCheckpointRequiredDescriptionRule:
    message: str

    def check(self, item: ProfileCheckpoint) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileCheckpointValidator:
    """Runs every rule of a profile checkpoint."""

    rules: list[ProfileCheckpointRule]

    def validate(self, item: ProfileCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ProfileCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_checkpoint_validator() -> ProfileCheckpointValidator:
    return ProfileCheckpointValidator(
        rules=[ProfileCheckpointRequiredCodeRule(message="profile checkpoint needs an entry"), ProfileCheckpointFeatureNameLengthRule(max_length=120), ProfileCheckpointAllowedDescriptionRule(allowed=["seasonal", "manual"]), ProfileCheckpointActiveGuardRule(limit=80), ProfileCheckpointRequiredDescriptionRule(message="profile checkpoint needs an entry")],
    )


class ProfileCheckpointFactor(Protocol):
    """One step of the profile checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfileCheckpoint, value: float) -> float: ...


@dataclass
class MinimumProfileCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ProfileCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleProfileCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ProfileCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredProfileCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ProfileCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ProfileCheckpointDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: ProfileCheckpoint, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class RoundingProfileCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ProfileCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ProfileCheckpointEngine:
    """Runs the profile checkpoint steps in order and keeps a trace of each."""

    steps: list[ProfileCheckpointFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ProfileCheckpoint) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[ProfileCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_profile_checkpoint_engine() -> ProfileCheckpointEngine:
    return ProfileCheckpointEngine(
        steps=[MinimumProfileCheckpointAdjuster(minimum=10.6), TitleProfileCheckpointAdjuster(factors={"north": 0.84}), TieredProfileCheckpointAdjuster(bounds=[534.0, 3173.0, 5040.0, 9886.0], rates=[0.88, 0.9, 0.88, 0.82]), ProfileCheckpointDriftOffsetAdjuster(weight=0.09), RoundingProfileCheckpointAdjuster(step=0.1)],
        trace=[],
        floor=1.4,
        ceiling=65490.7,
    )


@dataclass
class ProfileCheckpointView:
    """How screens and exports show a profile checkpoint."""

    code: str
    title_text: str
    feature_name: str
    quantity: str
    version_text: str
    active: str
    drift: str
    description: str
    contact_email: str
    phone: str
    cost: str
    status_label: str


def to_profile_checkpoint_view(item: ProfileCheckpoint) -> ProfileCheckpointView:
    return ProfileCheckpointView(
        code=truncate(item.code, 80),
        title_text=item.title,
        feature_name=truncate(item.feature_name, 40),
        quantity=str(item.quantity),
        version_text=str(item.version),
        active=f"{item.active}",
        drift=format(item.drift, ".2f"),
        description=item.description,
        contact_email=truncate(item.contact_email, 80),
        phone=item.phone,
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_profile_checkpoint_views(items: list[ProfileCheckpoint]) -> list[ProfileCheckpointView]:
    views: list[ProfileCheckpointView] = []
    for item in items:
        views.append(to_profile_checkpoint_view(item))
    return views


def sum_profile_checkpoint_view(view: ProfileCheckpointView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_version = int(view.version_text)
    parsed_drift = float(view.drift)
    return float(parsed_quantity) + float(parsed_version) + parsed_drift


@dataclass
class ProfileCheckpointReport:
    """Totals of profile checkpoints by title."""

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


def build_profile_checkpoint_report(
    title: str,
    items: list[ProfileCheckpoint],
    clock: Clock,
) -> ProfileCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ProfileCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def profile_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_profile_checkpoint(score: float) -> str:
    """Names the band a profile checkpoint score falls in."""
    if score < 31.0:
        return "high"
    if score < 62.3:
        return "minimal"
    return "elevated"


def profile_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
