"""Connector reviews: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ConnectorReviewStatus(StrEnum):
    """Where a connector review is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConnectorReview:
    """The record of a connector review and its current status."""

    code: str
    name: str
    category: str
    country: str
    feature_name: str
    active: bool
    quantity: int
    status: ConnectorReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorReviewStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConnectorReviewStatus) -> bool:
        match self.status:
            case ConnectorReviewStatus.DRAFT:
                match next_:
                    case ConnectorReviewStatus.PENDING | ConnectorReviewStatus.SUSPENDED:
                        return True
                return False
            case ConnectorReviewStatus.PENDING:
                return next_ == ConnectorReviewStatus.SUSPENDED or next_ == ConnectorReviewStatus.CLOSED
            case ConnectorReviewStatus.ACTIVE:
                match next_:
                    case ConnectorReviewStatus.SUSPENDED:
                        return True
                return False
            case ConnectorReviewStatus.SUSPENDED:
                return next_ == ConnectorReviewStatus.CLOSED
        return False

    def move_to(self, next_: ConnectorReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'connector review'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> ConnectorReview:
        return ConnectorReview(
            code=self.code,
            name=self.name,
            category=self.category,
            country=self.country,
            feature_name=self.feature_name,
            active=self.active,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_connector_review(code: str, name: str) -> ConnectorReview:
    """Starts a connector review in status draft."""
    return ConnectorReview(
        code=code,
        name=name,
        category="",
        country="",
        feature_name="",
        active=False,
        quantity=0,
        status=ConnectorReviewStatus.DRAFT,
    )


class ConnectorReviewRule(Protocol):
    """A rule a connector review must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorReview) -> list[str]: ...


@dataclass
class ConnectorReviewRequiredNameRule:
    message: str

    def check(self, item: ConnectorReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorReviewRequiredCountryRule:
    message: str

    def check(self, item: ConnectorReview) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorReviewQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ConnectorReview) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConnectorReviewCountryLengthRule:
    max_length: int

    def check(self, item: ConnectorReview) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorReviewCodePrefixRule:
    prefix: str

    def check(self, item: ConnectorReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConnectorReviewCategoryLengthRule:
    max_length: int

    def check(self, item: ConnectorReview) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorReviewValidator:
    """Runs every rule of a connector review."""

    rules: list[ConnectorReviewRule]

    def validate(self, item: ConnectorReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConnectorReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_review_validator() -> ConnectorReviewValidator:
    return ConnectorReviewValidator(
        rules=[ConnectorReviewRequiredNameRule(message="connector review needs this field"), ConnectorReviewRequiredCountryRule(message="connector review needs this field"), ConnectorReviewQuantityRangeRule(min=32, max=32), ConnectorReviewCountryLengthRule(max_length=1000), ConnectorReviewCodePrefixRule(prefix="Q"), ConnectorReviewCategoryLengthRule(max_length=3600)],
    )


@dataclass
class ConnectorReviewView:
    """How screens and exports show a connector review."""

    code_text: str
    name: str
    category_text: str
    country: str
    feature_name: str
    active_text: str
    quantity: str
    status_label: str


def to_connector_review_view(item: ConnectorReview) -> ConnectorReviewView:
    return ConnectorReviewView(
        code_text=item.code,
        name=item.name,
        category_text=item.category,
        country=item.country,
        feature_name=truncate(item.feature_name, 120),
        active_text=f"{item.active}",
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_connector_review_views(items: list[ConnectorReview]) -> list[ConnectorReviewView]:
    views: list[ConnectorReviewView] = []
    for item in items:
        views.append(to_connector_review_view(item))
    return views


def sum_connector_review_view(view: ConnectorReviewView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


def connector_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def connector_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 52230.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 52230.0:
            break
        spent += amount
        accepted += 1
    return accepted


def connector_review_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_connector_review(score: float) -> str:
    """Names the band a connector review score falls in."""
    if score < 32.1:
        return "medium"
    if score < 77.6:
        return "low"
    return "watch"
