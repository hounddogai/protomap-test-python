"""Manual incident thresholds: the record, its validation rules, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.manifests.check_run_manifest import CheckRunManifest
from acme_data.domains.quality.check_run.manifests.weighted_check_run_schedule import (
    weighted_check_run_schedule_weight,
)
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ManualIncidentThresholdStatus(StrEnum):
    """Where a manual incident threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualIncidentThreshold:
    """The record of a manual incident threshold and its current status."""

    code: str
    label: str
    row_count: int
    amount: float
    model_id: str
    notes: str
    name: str
    description: str
    currency: str
    category: str
    source: str
    status: ManualIncidentThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualIncidentThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualIncidentThresholdStatus) -> bool:
        match self.status:
            case ManualIncidentThresholdStatus.NEW:
                match next_:
                    case ManualIncidentThresholdStatus.RUNNING:
                        return True
                return False
            case ManualIncidentThresholdStatus.QUEUED:
                return next_ == ManualIncidentThresholdStatus.DONE or next_ == ManualIncidentThresholdStatus.FAILED
            case ManualIncidentThresholdStatus.RUNNING:
                return next_ == ManualIncidentThresholdStatus.DONE or next_ == ManualIncidentThresholdStatus.FAILED
            case ManualIncidentThresholdStatus.DONE:
                return next_ == ManualIncidentThresholdStatus.FAILED
        return False

    def move_to(self, next_: ManualIncidentThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual incident threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'manual incident threshold'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.row_count) * self.amount, 2)

    def copy(self) -> ManualIncidentThreshold:
        return ManualIncidentThreshold(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            amount=self.amount,
            model_id=self.model_id,
            notes=self.notes,
            name=self.name,
            description=self.description,
            currency=self.currency,
            category=self.category,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_manual_incident_threshold(code: str, label: str) -> ManualIncidentThreshold:
    """Starts a manual incident threshold in status new."""
    return ManualIncidentThreshold(
        code=code,
        label=label,
        row_count=0,
        amount=0.0,
        model_id="",
        notes="",
        name="",
        description="",
        currency="",
        category="",
        source="",
        status=ManualIncidentThresholdStatus.NEW,
    )


class ManualIncidentThresholdRule(Protocol):
    """A rule a manual incident threshold must pass. Check returns its problems, or none."""

    def check(self, item: ManualIncidentThreshold) -> list[str]: ...


@dataclass
class ManualIncidentThresholdNotesLengthRule:
    max_length: int

    def check(self, item: ManualIncidentThreshold) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualIncidentThresholdModelIdLengthRule:
    max_length: int

    def check(self, item: ManualIncidentThreshold) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualIncidentThresholdRequiredModelIdRule:
    message: str

    def check(self, item: ManualIncidentThreshold) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualIncidentThresholdValidator:
    """Runs every rule of a manual incident threshold."""

    rules: list[ManualIncidentThresholdRule]

    def validate(self, item: ManualIncidentThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualIncidentThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualIncidentThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_incident_threshold_validator() -> ManualIncidentThresholdValidator:
    return ManualIncidentThresholdValidator(
        rules=[ManualIncidentThresholdNotesLengthRule(max_length=80), ManualIncidentThresholdModelIdLengthRule(max_length=16), ManualIncidentThresholdRequiredModelIdRule(message="manual incident threshold needs this field")],
    )


@dataclass
class ManualIncidentThresholdView:
    """How screens and exports show a manual incident threshold."""

    code: str
    label: str
    row_count: str
    amount: str
    model_id: str
    notes: str
    name: str
    description: str
    currency: str
    category: str
    source: str
    status_label: str


def to_manual_incident_threshold_view(item: ManualIncidentThreshold) -> ManualIncidentThresholdView:
    return ManualIncidentThresholdView(
        code=truncate(item.code, 64),
        label=truncate(item.label, 80),
        row_count=str(item.row_count),
        amount=format(item.amount, ".2f"),
        model_id=item.model_id,
        notes=item.notes,
        name=item.name,
        description=truncate(item.description, 80),
        currency=item.currency,
        category=truncate(item.category, 40),
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_manual_incident_threshold_views(items: list[ManualIncidentThreshold]) -> list[ManualIncidentThresholdView]:
    views: list[ManualIncidentThresholdView] = []
    for item in items:
        views.append(to_manual_incident_threshold_view(item))
    return views


def sum_manual_incident_threshold_view(view: ManualIncidentThresholdView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_amount = float(view.amount)
    return float(parsed_row_count) + parsed_amount


def probe_manual_incident_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-incident-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_manual_incident_threshold_code(code: str) -> str:
    """Puts a manual incident threshold code in its canonical MIT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MIT-"):
        return clean
    return f"MIT-{clean.replace(' ', '-')}"


def manual_incident_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_check_run_manifests_for_threshold(items: list[CheckRunManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_manual_incident_thresholds_from_manifest(items: list[CheckRunManifest]) -> list[ManualIncidentThreshold]:
    out: list[ManualIncidentThreshold] = []
    for item in items:
        derived = new_manual_incident_threshold(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def allocate_manual_incident_threshold(item: ManualIncidentThreshold) -> float:
    return weighted_check_run_schedule_weight(4, True)
