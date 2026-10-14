"""Variant targets: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class VariantTargetStatus(StrEnum):
    """Where a variant target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class VariantTarget:
    """A variant target as the variant team keeps it."""

    code: str
    label: str
    window_days: int
    model_id: str
    created_at: int
    attributes: dict[str, str]
    limit: int
    revision: int
    status: VariantTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: VariantTargetStatus) -> bool:
        match self.status:
            case VariantTargetStatus.NEW:
                return next_ == VariantTargetStatus.DONE
            case VariantTargetStatus.QUEUED:
                match next_:
                    case VariantTargetStatus.RUNNING | VariantTargetStatus.FAILED:
                        return True
                return False
            case VariantTargetStatus.RUNNING:
                match next_:
                    case VariantTargetStatus.DONE | VariantTargetStatus.FAILED:
                        return True
                return False
            case VariantTargetStatus.DONE:
                return next_ == VariantTargetStatus.FAILED
        return False

    def move_to(self, next_: VariantTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_volume(self) -> float:
        return round(float(self.limit) * float(self.window_days), 2)

    def copy(self) -> VariantTarget:
        return VariantTarget(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            model_id=self.model_id,
            created_at=self.created_at,
            attributes=self.attributes,
            limit=self.limit,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_variant_target(code: str, label: str) -> VariantTarget:
    """Starts a variant target in status new."""
    return VariantTarget(
        code=code,
        label=label,
        window_days=0,
        model_id="",
        created_at=0,
        attributes={},
        limit=0,
        revision=0,
        status=VariantTargetStatus.NEW,
    )


class VariantTargetRule(Protocol):
    """A rule a variant target must pass. Check returns its problems, or none."""

    def check(self, item: VariantTarget) -> list[str]: ...


@dataclass
class VariantTargetRequiredModelIdRule:
    message: str

    def check(self, item: VariantTarget) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantTargetRevisionRangeRule:
    min: int
    max: int

    def check(self, item: VariantTarget) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class VariantTargetLimitRangeRule:
    min: int
    max: int

    def check(self, item: VariantTarget) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class VariantTargetWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: VariantTarget) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class VariantTargetModelIdLengthRule:
    max_length: int

    def check(self, item: VariantTarget) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantTargetValidator:
    """Runs every rule of a variant target."""

    rules: list[VariantTargetRule]

    def validate(self, item: VariantTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: VariantTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_target_validator() -> VariantTargetValidator:
    return VariantTargetValidator(
        rules=[VariantTargetRequiredModelIdRule(message="variant target needs a value"), VariantTargetRevisionRangeRule(min=86400, max=86400), VariantTargetLimitRangeRule(min=120, max=3600), VariantTargetWindowDaysRangeRule(min=120, max=255), VariantTargetModelIdLengthRule(max_length=120)],
    )


@dataclass
class VariantTargetView:
    """How screens and exports show a variant target."""

    code: str
    label: str
    window_days: str
    model_id: str
    created_at: str
    limit: str
    revision: str
    status_label: str


def to_variant_target_view(item: VariantTarget) -> VariantTargetView:
    return VariantTargetView(
        code=truncate(item.code, 64),
        label=truncate(item.label, 64),
        window_days=str(item.window_days),
        model_id=item.model_id,
        created_at=str(item.created_at),
        limit=str(item.limit),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_variant_target_views(items: list[VariantTarget]) -> list[VariantTargetView]:
    views: list[VariantTargetView] = []
    for item in items:
        views.append(to_variant_target_view(item))
    return views


def sum_variant_target_view(view: VariantTargetView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_created_at = int(view.created_at)
    parsed_limit = int(view.limit)
    return float(parsed_window_days) + float(parsed_created_at) + float(parsed_limit)


def variant_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86999.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86999.0:
            break
        spent += amount
        accepted += 1
    return accepted


def variant_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.3
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_variant_target_code(code: str) -> str:
    """Puts a variant target code in its canonical VT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VT-"):
        return clean
    return f"VT-{clean.replace(' ', '-')}"
