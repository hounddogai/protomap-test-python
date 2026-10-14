"""Parameter digests: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ParameterDigestStatus(StrEnum):
    """Where a parameter digest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ParameterDigest:
    """One parameter digest, with what the planners need to act on it."""

    code: str
    title: str
    score: float
    budget: float
    currency: str
    dataset_id: str
    watermark: int
    status: ParameterDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterDigestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ParameterDigestStatus) -> bool:
        match self.status:
            case ParameterDigestStatus.REQUESTED:
                match next_:
                    case ParameterDigestStatus.REVOKED:
                        return True
                return False
            case ParameterDigestStatus.GRANTED:
                return next_ == ParameterDigestStatus.REVOKED or next_ == ParameterDigestStatus.EXPIRED
            case ParameterDigestStatus.REVOKED:
                match next_:
                    case ParameterDigestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ParameterDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_total(self) -> float:
        return round(float(self.watermark) - self.budget, 2)

    def copy(self) -> ParameterDigest:
        return ParameterDigest(
            code=self.code,
            title=self.title,
            score=self.score,
            budget=self.budget,
            currency=self.currency,
            dataset_id=self.dataset_id,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_parameter_digest(code: str, title: str) -> ParameterDigest:
    """Starts a parameter digest in status requested."""
    return ParameterDigest(
        code=code,
        title=title,
        score=0.0,
        budget=0.0,
        currency="",
        dataset_id="",
        watermark=0,
        status=ParameterDigestStatus.REQUESTED,
    )


class ParameterDigestRule(Protocol):
    """A rule a parameter digest must pass. Check returns its problems, or none."""

    def check(self, item: ParameterDigest) -> list[str]: ...


@dataclass
class ParameterDigestAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ParameterDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is above maximum"]
        return []


@dataclass
class ParameterDigestRequiredCodeRule:
    message: str

    def check(self, item: ParameterDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterDigestRequiredDatasetIdRule:
    message: str

    def check(self, item: ParameterDigest) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterDigestValidator:
    """Runs every rule of a parameter digest."""

    rules: list[ParameterDigestRule]

    def validate(self, item: ParameterDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ParameterDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_digest_validator() -> ParameterDigestValidator:
    return ParameterDigestValidator(
        rules=[ParameterDigestAllowedTitleRule(allowed=["strict"]), ParameterDigestRequiredCodeRule(message="parameter digest needs an entry"), ParameterDigestRequiredDatasetIdRule(message="parameter digest needs this field")],
    )


@dataclass
class ParameterDigestView:
    """How screens and exports show a parameter digest."""

    code: str
    title: str
    score: str
    budget: str
    currency: str
    dataset_id: str
    watermark: str
    status_label: str


def to_parameter_digest_view(item: ParameterDigest) -> ParameterDigestView:
    return ParameterDigestView(
        code=item.code,
        title=item.title,
        score=format(item.score, ".2f"),
        budget=format(item.budget, ".2f"),
        currency=item.currency,
        dataset_id=truncate(item.dataset_id, 64),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_digest_views(items: list[ParameterDigest]) -> list[ParameterDigestView]:
    views: list[ParameterDigestView] = []
    for item in items:
        views.append(to_parameter_digest_view(item))
    return views


def sum_parameter_digest_view(view: ParameterDigestView) -> float:
    parsed_score = float(view.score)
    parsed_budget = float(view.budget)
    parsed_watermark = int(view.watermark)
    return parsed_score + parsed_budget + float(parsed_watermark)


def parameter_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91769.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91769.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_parameter_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def parameter_digest_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
