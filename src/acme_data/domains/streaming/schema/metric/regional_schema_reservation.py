"""Regional schema reservations: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalSchemaReservationStatus(StrEnum):
    """Where a regional schema reservation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalSchemaReservation:
    """One regional schema reservation, with what the planners need to act on it."""

    code: str
    label: str
    margin: float
    capacity: int
    owner_id: str
    limit: int
    channel: str
    maximum: float
    status: RegionalSchemaReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalSchemaReservationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalSchemaReservationStatus) -> bool:
        match self.status:
            case RegionalSchemaReservationStatus.CREATED:
                match next_:
                    case RegionalSchemaReservationStatus.PUBLISHED | RegionalSchemaReservationStatus.RETIRED:
                        return True
                return False
            case RegionalSchemaReservationStatus.VALIDATED:
                return next_ == RegionalSchemaReservationStatus.PUBLISHED or next_ == RegionalSchemaReservationStatus.RETIRED
            case RegionalSchemaReservationStatus.PUBLISHED:
                return next_ == RegionalSchemaReservationStatus.RETIRED
        return False

    def move_to(self, next_: RegionalSchemaReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional schema reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional schema reservation'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.limit) * float(self.capacity), 2)

    def copy(self) -> RegionalSchemaReservation:
        return RegionalSchemaReservation(
            code=self.code,
            label=self.label,
            margin=self.margin,
            capacity=self.capacity,
            owner_id=self.owner_id,
            limit=self.limit,
            channel=self.channel,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_regional_schema_reservation(code: str, label: str) -> RegionalSchemaReservation:
    """Starts a regional schema reservation in status created."""
    return RegionalSchemaReservation(
        code=code,
        label=label,
        margin=0.0,
        capacity=0,
        owner_id="",
        limit=0,
        channel="",
        maximum=0.0,
        status=RegionalSchemaReservationStatus.CREATED,
    )


class RegionalSchemaReservationRule(Protocol):
    """A rule a regional schema reservation must pass. Check returns its problems, or none."""

    def check(self, item: RegionalSchemaReservation) -> list[str]: ...


@dataclass
class RegionalSchemaReservationCodeLengthRule:
    max_length: int

    def check(self, item: RegionalSchemaReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalSchemaReservationRequiredLabelRule:
    message: str

    def check(self, item: RegionalSchemaReservation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalSchemaReservationLimitRangeRule:
    min: int
    max: int

    def check(self, item: RegionalSchemaReservation) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class RegionalSchemaReservationRequiredOwnerIdRule:
    message: str

    def check(self, item: RegionalSchemaReservation) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalSchemaReservationMaximumRangeRule:
    min: float
    max: float

    def check(self, item: RegionalSchemaReservation) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalSchemaReservationRequiredChannelRule:
    message: str

    def check(self, item: RegionalSchemaReservation) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalSchemaReservationValidator:
    """Runs every rule of a regional schema reservation."""

    rules: list[RegionalSchemaReservationRule]

    def validate(self, item: RegionalSchemaReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalSchemaReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalSchemaReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_schema_reservation_validator() -> RegionalSchemaReservationValidator:
    return RegionalSchemaReservationValidator(
        rules=[RegionalSchemaReservationCodeLengthRule(max_length=32), RegionalSchemaReservationRequiredLabelRule(message="regional schema reservation needs this field"), RegionalSchemaReservationLimitRangeRule(min=1000, max=3600), RegionalSchemaReservationRequiredOwnerIdRule(message="regional schema reservation needs a value"), RegionalSchemaReservationMaximumRangeRule(min=0.8, max=1083.9), RegionalSchemaReservationRequiredChannelRule(message="regional schema reservation needs a value")],
    )


class RegionalSchemaReservationAdjuster(Protocol):
    """One step of the regional schema reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalSchemaReservation, value: float) -> float: ...


@dataclass
class TieredRegionalSchemaReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalSchemaReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapRegionalSchemaReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalSchemaReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalSchemaReservationMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: RegionalSchemaReservation, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class RegionalSchemaReservationEngine:
    """Runs the regional schema reservation steps in order and keeps a trace of each."""

    steps: list[RegionalSchemaReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalSchemaReservation) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalSchemaReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_schema_reservation_engine() -> RegionalSchemaReservationEngine:
    return RegionalSchemaReservationEngine(
        steps=[TieredRegionalSchemaReservationAdjuster(bounds=[2249.0, 2494.0, 4737.0, 8168.0], rates=[1.05, 0.97, 1.09, 0.98]), CapRegionalSchemaReservationAdjuster(cap=41847.0), RegionalSchemaReservationMaximumOffsetAdjuster(weight=0.48)],
        trace=[],
        floor=4.9,
        ceiling=89822.4,
    )


@dataclass
class RegionalSchemaReservationView:
    """How screens and exports show a regional schema reservation."""

    code_text: str
    label: str
    margin: str
    capacity_text: str
    owner_id_text: str
    limit: str
    channel: str
    maximum: str
    status_label: str


def to_regional_schema_reservation_view(item: RegionalSchemaReservation) -> RegionalSchemaReservationView:
    return RegionalSchemaReservationView(
        code_text=item.code,
        label=item.label,
        margin=format(item.margin, ".2f"),
        capacity_text=str(item.capacity),
        owner_id_text=truncate(item.owner_id, 40),
        limit=str(item.limit),
        channel=truncate(item.channel, 40),
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_schema_reservation_views(
    items: list[RegionalSchemaReservation],
) -> list[RegionalSchemaReservationView]:
    views: list[RegionalSchemaReservationView] = []
    for item in items:
        views.append(to_regional_schema_reservation_view(item))
    return views


def sum_regional_schema_reservation_view(view: RegionalSchemaReservationView) -> float:
    parsed_margin = float(view.margin)
    parsed_capacity = int(view.capacity_text)
    parsed_limit = int(view.limit)
    return parsed_margin + float(parsed_capacity) + float(parsed_limit)


def regional_schema_reservation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def regional_schema_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.35
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_regional_schema_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-schema-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_schema_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 8857.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 8857.0:
            break
        spent += amount
        accepted += 1
    return accepted
