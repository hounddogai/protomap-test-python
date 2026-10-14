"""Guardrail preferences: the record, its validation rules, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.entry.experiment_entry import experiment_entry_bucket
from acme_data.domains.experimentation.experiment.entry.experiment_override import ExperimentOverride
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class GuardrailPreferenceStatus(StrEnum):
    """Where a guardrail preference is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GuardrailPreference:
    """One guardrail preference, with what the planners need to act on it."""

    code: str
    name: str
    attributes: dict[str, str]
    job_id: str
    feature_name: str
    amount: float
    status: GuardrailPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailPreferenceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GuardrailPreferenceStatus) -> bool:
        match self.status:
            case GuardrailPreferenceStatus.PROPOSED:
                return next_ == GuardrailPreferenceStatus.REJECTED
            case GuardrailPreferenceStatus.APPROVED:
                match next_:
                    case GuardrailPreferenceStatus.WITHDRAWN:
                        return True
                return False
            case GuardrailPreferenceStatus.REJECTED:
                return next_ == GuardrailPreferenceStatus.WITHDRAWN
        return False

    def move_to(self, next_: GuardrailPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> GuardrailPreference:
        return GuardrailPreference(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            job_id=self.job_id,
            feature_name=self.feature_name,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_guardrail_preference(code: str, name: str) -> GuardrailPreference:
    """Starts a guardrail preference in status proposed."""
    return GuardrailPreference(
        code=code,
        name=name,
        attributes={},
        job_id="",
        feature_name="",
        amount=0.0,
        status=GuardrailPreferenceStatus.PROPOSED,
    )


class GuardrailPreferenceRule(Protocol):
    """A rule a guardrail preference must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailPreference) -> list[str]: ...


@dataclass
class GuardrailPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: GuardrailPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailPreferenceRequiredCodeRule:
    message: str

    def check(self, item: GuardrailPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailPreferenceRequiredFeatureNameRule:
    message: str

    def check(self, item: GuardrailPreference) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailPreferenceValidator:
    """Runs every rule of a guardrail preference."""

    rules: list[GuardrailPreferenceRule]

    def validate(self, item: GuardrailPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_preference_validator() -> GuardrailPreferenceValidator:
    return GuardrailPreferenceValidator(
        rules=[GuardrailPreferenceCodeLengthRule(max_length=1000), GuardrailPreferenceRequiredCodeRule(message="guardrail preference needs an entry"), GuardrailPreferenceRequiredFeatureNameRule(message="guardrail preference needs this field")],
    )


@dataclass
class GuardrailPreferenceView:
    """How screens and exports show a guardrail preference."""

    code: str
    name: str
    job_id_text: str
    feature_name: str
    amount: str
    status_label: str


def to_guardrail_preference_view(item: GuardrailPreference) -> GuardrailPreferenceView:
    return GuardrailPreferenceView(
        code=item.code,
        name=item.name,
        job_id_text=item.job_id,
        feature_name=item.feature_name,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_preference_views(items: list[GuardrailPreference]) -> list[GuardrailPreferenceView]:
    views: list[GuardrailPreferenceView] = []
    for item in items:
        views.append(to_guardrail_preference_view(item))
    return views


def sum_guardrail_preference_view(view: GuardrailPreferenceView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


def merge_guardrail_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def guardrail_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_guardrail_preference_code(code: str) -> str:
    """Puts a guardrail preference code in its canonical GP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GP-"):
        return clean
    return f"GP-{clean.replace(' ', '-')}"


def guardrail_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def summarize_experiment_overrides_for_preference(items: list[ExperimentOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_guardrail_preferences_from_override(items: list[ExperimentOverride]) -> list[GuardrailPreference]:
    out: list[GuardrailPreference] = []
    for item in items:
        derived = new_guardrail_preference(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def rank_guardrail_preference(item: GuardrailPreference) -> str:
    return experiment_entry_bucket(item.measured_value())
