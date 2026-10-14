"""Tiered query plan items: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class TieredQueryPlanItemStatus(StrEnum):
    """Where a tiered query plan item is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredQueryPlanItem:
    """The record of a tiered query plan item and its current status."""

    code: str
    title: str
    contact_email: str
    freshness_hours: int
    source: str
    attributes: dict[str, str]
    maximum: float
    status: TieredQueryPlanItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredQueryPlanItemStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredQueryPlanItemStatus) -> bool:
        match self.status:
            case TieredQueryPlanItemStatus.DRAFT:
                return next_ == TieredQueryPlanItemStatus.SUSPENDED or next_ == TieredQueryPlanItemStatus.CLOSED
            case TieredQueryPlanItemStatus.PENDING:
                return next_ == TieredQueryPlanItemStatus.ACTIVE or next_ == TieredQueryPlanItemStatus.CLOSED
            case TieredQueryPlanItemStatus.ACTIVE:
                return next_ == TieredQueryPlanItemStatus.SUSPENDED or next_ == TieredQueryPlanItemStatus.CLOSED
            case TieredQueryPlanItemStatus.SUSPENDED:
                match next_:
                    case TieredQueryPlanItemStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredQueryPlanItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered query plan item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered query plan item'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_volume(self) -> float:
        return round(self.maximum + float(self.freshness_hours), 2)

    def copy(self) -> TieredQueryPlanItem:
        return TieredQueryPlanItem(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            freshness_hours=self.freshness_hours,
            source=self.source,
            attributes=self.attributes,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_tiered_query_plan_item(code: str, title: str) -> TieredQueryPlanItem:
    """Starts a tiered query plan item in status draft."""
    return TieredQueryPlanItem(
        code=code,
        title=title,
        contact_email="",
        freshness_hours=0,
        source="",
        attributes={},
        maximum=0.0,
        status=TieredQueryPlanItemStatus.DRAFT,
    )


class TieredQueryPlanItemRule(Protocol):
    """A rule a tiered query plan item must pass. Check returns its problems, or none."""

    def check(self, item: TieredQueryPlanItem) -> list[str]: ...


@dataclass
class TieredQueryPlanItemRequiredSourceRule:
    message: str

    def check(self, item: TieredQueryPlanItem) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredQueryPlanItemMaximumRangeRule:
    min: float
    max: float

    def check(self, item: TieredQueryPlanItem) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class TieredQueryPlanItemCodeLengthRule:
    max_length: int

    def check(self, item: TieredQueryPlanItem) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredQueryPlanItemSourceLengthRule:
    max_length: int

    def check(self, item: TieredQueryPlanItem) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredQueryPlanItemRequiredTitleRule:
    message: str

    def check(self, item: TieredQueryPlanItem) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredQueryPlanItemValidator:
    """Runs every rule of a tiered query plan item."""

    rules: list[TieredQueryPlanItemRule]

    def validate(self, item: TieredQueryPlanItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredQueryPlanItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredQueryPlanItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_query_plan_item_validator() -> TieredQueryPlanItemValidator:
    return TieredQueryPlanItemValidator(
        rules=[TieredQueryPlanItemRequiredSourceRule(message="tiered query plan item needs this field"), TieredQueryPlanItemMaximumRangeRule(min=4.5, max=2953.7), TieredQueryPlanItemCodeLengthRule(max_length=1000), TieredQueryPlanItemSourceLengthRule(max_length=255), TieredQueryPlanItemRequiredTitleRule(message="tiered query plan item needs a value")],
    )


class TieredQueryPlanItemFactor(Protocol):
    """One step of the tiered query plan item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredQueryPlanItem, value: float) -> float: ...


@dataclass
class MinimumTieredQueryPlanItemAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredQueryPlanItem, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredQueryPlanItemMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: TieredQueryPlanItem, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class SourceTieredQueryPlanItemAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: TieredQueryPlanItem, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredTieredQueryPlanItemAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredQueryPlanItem, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentTieredQueryPlanItemAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredQueryPlanItem, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTieredQueryPlanItemAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredQueryPlanItem, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredQueryPlanItemEngine:
    """Runs the tiered query plan item steps in order and keeps a trace of each."""

    steps: list[TieredQueryPlanItemFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredQueryPlanItem) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredQueryPlanItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_query_plan_item_engine() -> TieredQueryPlanItemEngine:
    return TieredQueryPlanItemEngine(
        steps=[MinimumTieredQueryPlanItemAdjuster(minimum=19.1), TieredQueryPlanItemMaximumOffsetAdjuster(weight=1.06), SourceTieredQueryPlanItemAdjuster(factors={"south": 1.16, "east": 1.26}), TieredTieredQueryPlanItemAdjuster(bounds=[658.0, 9495.0], rates=[0.89, 0.99]), PercentTieredQueryPlanItemAdjuster(percent=-8.9), CapTieredQueryPlanItemAdjuster(cap=8398.0)],
        trace=[],
        floor=0.2,
        ceiling=64825.3,
    )


@dataclass
class TieredQueryPlanItemView:
    """How screens and exports show a tiered query plan item."""

    code_text: str
    title_text: str
    contact_email: str
    freshness_hours: str
    source_text: str
    maximum: str
    status_label: str


def to_tiered_query_plan_item_view(item: TieredQueryPlanItem) -> TieredQueryPlanItemView:
    return TieredQueryPlanItemView(
        code_text=item.code,
        title_text=item.title,
        contact_email=truncate(item.contact_email, 40),
        freshness_hours=str(item.freshness_hours),
        source_text=item.source,
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_query_plan_item_views(items: list[TieredQueryPlanItem]) -> list[TieredQueryPlanItemView]:
    views: list[TieredQueryPlanItemView] = []
    for item in items:
        views.append(to_tiered_query_plan_item_view(item))
    return views


def sum_tiered_query_plan_item_view(view: TieredQueryPlanItemView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_maximum = float(view.maximum)
    return float(parsed_freshness_hours) + parsed_maximum


def merge_tiered_query_plan_item_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_tiered_query_plan_item_code(code: str) -> str:
    """Puts a tiered query plan item code in its canonical TQPI- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TQPI-"):
        return clean
    return f"TQPI-{clean.replace(' ', '-')}"
