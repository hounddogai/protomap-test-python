"""Shadow entries: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.targets.evaluation_bundle import EvaluationBundle
from acme_data.domains.mlops.evaluation.targets.evaluation_proposal import evaluation_proposal_bucket
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class ShadowEntryStatus(StrEnum):
    """Where a shadow entry is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ShadowEntry:
    """One shadow entry, with what the planners need to act on it."""

    code: str
    label: str
    capacity: int
    external_ref: str
    timezone: str
    notes: str
    limit: int
    region: str
    status: ShadowEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowEntryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ShadowEntryStatus) -> bool:
        match self.status:
            case ShadowEntryStatus.DRAFT:
                return next_ == ShadowEntryStatus.PENDING
            case ShadowEntryStatus.PENDING:
                return next_ == ShadowEntryStatus.ACTIVE or next_ == ShadowEntryStatus.SUSPENDED
            case ShadowEntryStatus.ACTIVE:
                match next_:
                    case ShadowEntryStatus.CLOSED:
                        return True
                return False
            case ShadowEntryStatus.SUSPENDED:
                return next_ == ShadowEntryStatus.CLOSED
        return False

    def move_to(self, next_: ShadowEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'shadow entry'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.limit) * float(self.capacity), 2)

    def copy(self) -> ShadowEntry:
        return ShadowEntry(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            external_ref=self.external_ref,
            timezone=self.timezone,
            notes=self.notes,
            limit=self.limit,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_shadow_entry(code: str, label: str) -> ShadowEntry:
    """Starts a shadow entry in status draft."""
    return ShadowEntry(
        code=code,
        label=label,
        capacity=0,
        external_ref="",
        timezone="",
        notes="",
        limit=0,
        region="",
        status=ShadowEntryStatus.DRAFT,
    )


class ShadowEntryRule(Protocol):
    """A rule a shadow entry must pass. Check returns its problems, or none."""

    def check(self, item: ShadowEntry) -> list[str]: ...


@dataclass
class ShadowEntryLabelLengthRule:
    max_length: int

    def check(self, item: ShadowEntry) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowEntryRequiredExternalRefRule:
    message: str

    def check(self, item: ShadowEntry) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowEntryExternalRefLengthRule:
    max_length: int

    def check(self, item: ShadowEntry) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowEntryRequiredTimezoneRule:
    message: str

    def check(self, item: ShadowEntry) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowEntryValidator:
    """Runs every rule of a shadow entry."""

    rules: list[ShadowEntryRule]

    def validate(self, item: ShadowEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ShadowEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_entry_validator() -> ShadowEntryValidator:
    return ShadowEntryValidator(
        rules=[ShadowEntryLabelLengthRule(max_length=16), ShadowEntryRequiredExternalRefRule(message="shadow entry needs a value"), ShadowEntryExternalRefLengthRule(max_length=255), ShadowEntryRequiredTimezoneRule(message="shadow entry needs a value")],
    )


class ShadowEntryFactor(Protocol):
    """One step of the shadow entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowEntry, value: float) -> float: ...


@dataclass
class MinimumShadowEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ShadowEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingShadowEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ShadowEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapShadowEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ShadowEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ShadowEntryEngine:
    """Runs the shadow entry steps in order and keeps a trace of each."""

    steps: list[ShadowEntryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ShadowEntry) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ShadowEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_shadow_entry_engine() -> ShadowEntryEngine:
    return ShadowEntryEngine(
        steps=[MinimumShadowEntryAdjuster(minimum=40.4), RoundingShadowEntryAdjuster(step=0.1), CapShadowEntryAdjuster(cap=34305.0)],
        trace=[],
        floor=2.1,
        ceiling=21575.0,
    )


@dataclass
class ShadowEntryView:
    """How screens and exports show a shadow entry."""

    code: str
    label: str
    capacity: str
    external_ref_text: str
    timezone: str
    notes_text: str
    limit: str
    region_text: str
    status_label: str


def to_shadow_entry_view(item: ShadowEntry) -> ShadowEntryView:
    return ShadowEntryView(
        code=item.code,
        label=item.label,
        capacity=str(item.capacity),
        external_ref_text=item.external_ref,
        timezone=item.timezone,
        notes_text=item.notes,
        limit=str(item.limit),
        region_text=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_shadow_entry_views(items: list[ShadowEntry]) -> list[ShadowEntryView]:
    views: list[ShadowEntryView] = []
    for item in items:
        views.append(to_shadow_entry_view(item))
    return views


def sum_shadow_entry_view(view: ShadowEntryView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_limit = int(view.limit)
    return float(parsed_capacity) + float(parsed_limit)


def shadow_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_shadow_entry(score: float) -> str:
    """Names the band a shadow entry score falls in."""
    if score < 9.5:
        return "minimal"
    if score < 35.2:
        return "low"
    if score < 87.9:
        return "elevated"
    return "medium"


def merge_shadow_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_evaluation_bundles_for_entry(items: list[EvaluationBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_shadow_entries_from_bundle(items: list[EvaluationBundle]) -> list[ShadowEntry]:
    out: list[ShadowEntry] = []
    for item in items:
        derived = new_shadow_entry(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def compute_shadow_entry(item: ShadowEntry) -> str:
    return evaluation_proposal_bucket(item.adjusted_load())
