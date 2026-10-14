"""Default classification entries: the record, its validation rules, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.certification_rollup.adaptive_certification_budget import (
    adaptive_certification_budget_weight,
)
from acme_data.domains.catalogops.certification.certification_rollup.capped_certification_window import (
    CappedCertificationWindow,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class DefaultClassificationEntryStatus(StrEnum):
    """Where a default classification entry is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultClassificationEntry:
    """The record of a default classification entry and its current status."""

    code: str
    name: str
    window_days: int
    expires_at: int
    currency: str
    status: DefaultClassificationEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultClassificationEntryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultClassificationEntryStatus) -> bool:
        match self.status:
            case DefaultClassificationEntryStatus.CREATED:
                return next_ == DefaultClassificationEntryStatus.PUBLISHED
            case DefaultClassificationEntryStatus.VALIDATED:
                match next_:
                    case DefaultClassificationEntryStatus.PUBLISHED:
                        return True
                return False
            case DefaultClassificationEntryStatus.PUBLISHED:
                return next_ == DefaultClassificationEntryStatus.RETIRED
        return False

    def move_to(self, next_: DefaultClassificationEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default classification entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_volume(self) -> float:
        return round(float(self.window_days) - float(self.expires_at), 2)

    def copy(self) -> DefaultClassificationEntry:
        return DefaultClassificationEntry(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            expires_at=self.expires_at,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_classification_entry(code: str, name: str) -> DefaultClassificationEntry:
    """Starts a default classification entry in status created."""
    return DefaultClassificationEntry(
        code=code,
        name=name,
        window_days=0,
        expires_at=0,
        currency="",
        status=DefaultClassificationEntryStatus.CREATED,
    )


class DefaultClassificationEntryRule(Protocol):
    """A rule a default classification entry must pass. Check returns its problems, or none."""

    def check(self, item: DefaultClassificationEntry) -> list[str]: ...


@dataclass
class DefaultClassificationEntryExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: DefaultClassificationEntry) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class DefaultClassificationEntryRequiredCodeRule:
    message: str

    def check(self, item: DefaultClassificationEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultClassificationEntryNameLengthRule:
    max_length: int

    def check(self, item: DefaultClassificationEntry) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultClassificationEntryCurrencyLengthRule:
    max_length: int

    def check(self, item: DefaultClassificationEntry) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultClassificationEntryRequiredCurrencyRule:
    message: str

    def check(self, item: DefaultClassificationEntry) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultClassificationEntryValidator:
    """Runs every rule of a default classification entry."""

    rules: list[DefaultClassificationEntryRule]

    def validate(self, item: DefaultClassificationEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultClassificationEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultClassificationEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_classification_entry_validator() -> DefaultClassificationEntryValidator:
    return DefaultClassificationEntryValidator(
        rules=[DefaultClassificationEntryExpiresAtRangeRule(min=64, max=86400), DefaultClassificationEntryRequiredCodeRule(message="default classification entry needs this field"), DefaultClassificationEntryNameLengthRule(max_length=80), DefaultClassificationEntryCurrencyLengthRule(max_length=120), DefaultClassificationEntryRequiredCurrencyRule(message="default classification entry needs an entry")],
    )


class DefaultClassificationEntryAdjuster(Protocol):
    """One step of the default classification entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultClassificationEntry, value: float) -> float: ...


@dataclass
class CapDefaultClassificationEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultClassificationEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredDefaultClassificationEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultClassificationEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentDefaultClassificationEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultClassificationEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultClassificationEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultClassificationEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultClassificationEntryEngine:
    """Runs the default classification entry steps in order and keeps a trace of each."""

    steps: list[DefaultClassificationEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultClassificationEntry) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultClassificationEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_classification_entry_engine() -> DefaultClassificationEntryEngine:
    return DefaultClassificationEntryEngine(
        steps=[CapDefaultClassificationEntryAdjuster(cap=42062.0), TieredDefaultClassificationEntryAdjuster(bounds=[17.0, 2936.0], rates=[0.97, 0.95]), PercentDefaultClassificationEntryAdjuster(percent=-15.4), RoundingDefaultClassificationEntryAdjuster(step=1.0)],
        trace=[],
        floor=3.8,
        ceiling=59089.2,
    )


def classify_default_classification_entry(score: float) -> str:
    """Names the band a default classification entry score falls in."""
    if score < 16.3:
        return "medium"
    if score < 25.2:
        return "high"
    if score < 41.9:
        return "elevated"
    if score < 77.1:
        return "low"
    return "critical"


def default_classification_entry_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_default_classification_entry_code(code: str) -> str:
    """Puts a default classification entry code in its canonical DCE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DCE-"):
        return clean
    return f"DCE-{clean.replace(' ', '-')}"


def merge_default_classification_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_capped_certification_windows_for_entry(items: list[CappedCertificationWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_default_classification_entries_from_window(
    items: list[CappedCertificationWindow],
) -> list[DefaultClassificationEntry]:
    out: list[DefaultClassificationEntry] = []
    for item in items:
        derived = new_default_classification_entry(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def merge_default_classification_entry(item: DefaultClassificationEntry) -> float:
    return adaptive_certification_budget_weight(2, True)
