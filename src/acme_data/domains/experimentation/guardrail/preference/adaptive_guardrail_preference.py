"""Adaptive guardrail preferences: the record, its validation rules, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.guardrail_reservation.guardrail_quota import GuardrailQuota
from acme_data.domains.experimentation.guardrail.guardrail_reservation.regional_guardrail_reservation import (
    regional_guardrail_reservation_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveGuardrailPreferenceStatus(StrEnum):
    """Where a adaptive guardrail preference is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveGuardrailPreference:
    """One adaptive guardrail preference, with what the planners need to act on it."""

    code: str
    label: str
    bytes_scanned: int
    channel: str
    maximum: float
    ends_at: int
    drift: float
    active: bool
    status: AdaptiveGuardrailPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveGuardrailPreferenceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveGuardrailPreferenceStatus) -> bool:
        match self.status:
            case AdaptiveGuardrailPreferenceStatus.NEW:
                match next_:
                    case AdaptiveGuardrailPreferenceStatus.QUEUED | AdaptiveGuardrailPreferenceStatus.FAILED:
                        return True
                return False
            case AdaptiveGuardrailPreferenceStatus.QUEUED:
                return next_ == AdaptiveGuardrailPreferenceStatus.RUNNING or next_ == AdaptiveGuardrailPreferenceStatus.FAILED
            case AdaptiveGuardrailPreferenceStatus.RUNNING:
                match next_:
                    case AdaptiveGuardrailPreferenceStatus.DONE:
                        return True
                return False
            case AdaptiveGuardrailPreferenceStatus.DONE:
                return next_ == AdaptiveGuardrailPreferenceStatus.FAILED
        return False

    def move_to(self, next_: AdaptiveGuardrailPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive guardrail preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'adaptive guardrail preference'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.maximum * self.drift, 2)

    def copy(self) -> AdaptiveGuardrailPreference:
        return AdaptiveGuardrailPreference(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            channel=self.channel,
            maximum=self.maximum,
            ends_at=self.ends_at,
            drift=self.drift,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_adaptive_guardrail_preference(code: str, label: str) -> AdaptiveGuardrailPreference:
    """Starts a adaptive guardrail preference in status new."""
    return AdaptiveGuardrailPreference(
        code=code,
        label=label,
        bytes_scanned=0,
        channel="",
        maximum=0.0,
        ends_at=0,
        drift=0.0,
        active=False,
        status=AdaptiveGuardrailPreferenceStatus.NEW,
    )


class AdaptiveGuardrailPreferenceRule(Protocol):
    """A rule a adaptive guardrail preference must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveGuardrailPreference) -> list[str]: ...


@dataclass
class AdaptiveGuardrailPreferenceRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveGuardrailPreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveGuardrailPreferenceRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveGuardrailPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveGuardrailPreferenceMaximumRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveGuardrailPreference) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveGuardrailPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveGuardrailPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveGuardrailPreferenceValidator:
    """Runs every rule of a adaptive guardrail preference."""

    rules: list[AdaptiveGuardrailPreferenceRule]

    def validate(self, item: AdaptiveGuardrailPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveGuardrailPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveGuardrailPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_guardrail_preference_validator() -> AdaptiveGuardrailPreferenceValidator:
    return AdaptiveGuardrailPreferenceValidator(
        rules=[AdaptiveGuardrailPreferenceRequiredLabelRule(message="adaptive guardrail preference needs an entry"), AdaptiveGuardrailPreferenceRequiredCodeRule(message="adaptive guardrail preference needs a value"), AdaptiveGuardrailPreferenceMaximumRangeRule(min=0.2, max=2100.1), AdaptiveGuardrailPreferenceCodeLengthRule(max_length=86400)],
    )


@dataclass
class AdaptiveGuardrailPreferenceView:
    """How screens and exports show a adaptive guardrail preference."""

    code: str
    label_text: str
    bytes_scanned: str
    channel: str
    maximum: str
    ends_at_text: str
    drift_text: str
    active_text: str
    status_label: str


def to_adaptive_guardrail_preference_view(item: AdaptiveGuardrailPreference) -> AdaptiveGuardrailPreferenceView:
    return AdaptiveGuardrailPreferenceView(
        code=item.code,
        label_text=item.label,
        bytes_scanned=str(item.bytes_scanned),
        channel=item.channel,
        maximum=format(item.maximum, ".2f"),
        ends_at_text=str(item.ends_at),
        drift_text=format(item.drift, ".2f"),
        active_text=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_guardrail_preference_views(
    items: list[AdaptiveGuardrailPreference],
) -> list[AdaptiveGuardrailPreferenceView]:
    views: list[AdaptiveGuardrailPreferenceView] = []
    for item in items:
        views.append(to_adaptive_guardrail_preference_view(item))
    return views


def sum_adaptive_guardrail_preference_view(view: AdaptiveGuardrailPreferenceView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_maximum = float(view.maximum)
    parsed_ends_at = int(view.ends_at_text)
    return float(parsed_bytes_scanned) + parsed_maximum + float(parsed_ends_at)


@dataclass
class AdaptiveGuardrailPreferenceReport:
    """Totals of adaptive guardrail preferences by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_adaptive_guardrail_preference_report(
    title: str,
    items: list[AdaptiveGuardrailPreference],
    clock: Clock,
) -> AdaptiveGuardrailPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveGuardrailPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_adaptive_guardrail_preference_code(code: str) -> str:
    """Puts a adaptive guardrail preference code in its canonical AGP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AGP-"):
        return clean
    return f"AGP-{clean.replace(' ', '-')}"


def adaptive_guardrail_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 8853.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 8853.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_guardrail_quotas_for_preference(items: list[GuardrailQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_adaptive_guardrail_preferences_from_quota(
    items: list[GuardrailQuota],
) -> list[AdaptiveGuardrailPreference]:
    out: list[AdaptiveGuardrailPreference] = []
    for item in items:
        derived = new_adaptive_guardrail_preference(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def match_adaptive_guardrail_preference(item: AdaptiveGuardrailPreference) -> str:
    return regional_guardrail_reservation_bucket(item.net_exposure())
