"""Batched glossary term windows: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.text import normalize, truncate


class BatchedGlossaryTermWindowStatus(StrEnum):
    """Where a batched glossary term window is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedGlossaryTermWindow:
    """The record of a batched glossary term window and its current status."""

    code: str
    title: str
    sample_rate: float
    model_id: str
    null_ratio: float
    attributes: dict[str, str]
    feature_name: str
    attempts: int
    updated_at: int
    contact_email: str
    status: BatchedGlossaryTermWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedGlossaryTermWindowStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedGlossaryTermWindowStatus) -> bool:
        match self.status:
            case BatchedGlossaryTermWindowStatus.REQUESTED:
                match next_:
                    case BatchedGlossaryTermWindowStatus.EXPIRED:
                        return True
                return False
            case BatchedGlossaryTermWindowStatus.GRANTED:
                return next_ == BatchedGlossaryTermWindowStatus.REVOKED or next_ == BatchedGlossaryTermWindowStatus.EXPIRED
            case BatchedGlossaryTermWindowStatus.REVOKED:
                return next_ == BatchedGlossaryTermWindowStatus.EXPIRED
        return False

    def move_to(self, next_: BatchedGlossaryTermWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched glossary term window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_load(self) -> float:
        return round(float(self.attempts) * self.null_ratio, 2)

    def copy(self) -> BatchedGlossaryTermWindow:
        return BatchedGlossaryTermWindow(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            model_id=self.model_id,
            null_ratio=self.null_ratio,
            attributes=self.attributes,
            feature_name=self.feature_name,
            attempts=self.attempts,
            updated_at=self.updated_at,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_glossary_term_window(code: str, title: str) -> BatchedGlossaryTermWindow:
    """Starts a batched glossary term window in status requested."""
    return BatchedGlossaryTermWindow(
        code=code,
        title=title,
        sample_rate=0.0,
        model_id="",
        null_ratio=0.0,
        attributes={},
        feature_name="",
        attempts=0,
        updated_at=0,
        contact_email="",
        status=BatchedGlossaryTermWindowStatus.REQUESTED,
    )


class BatchedGlossaryTermWindowRule(Protocol):
    """A rule a batched glossary term window must pass. Check returns its problems, or none."""

    def check(self, item: BatchedGlossaryTermWindow) -> list[str]: ...


@dataclass
class BatchedGlossaryTermWindowTitleLengthRule:
    max_length: int

    def check(self, item: BatchedGlossaryTermWindow) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedGlossaryTermWindowRequiredCodeRule:
    message: str

    def check(self, item: BatchedGlossaryTermWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedGlossaryTermWindowAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: BatchedGlossaryTermWindow) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class BatchedGlossaryTermWindowCodePrefixRule:
    prefix: str

    def check(self, item: BatchedGlossaryTermWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedGlossaryTermWindowRequiredTitleRule:
    message: str

    def check(self, item: BatchedGlossaryTermWindow) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedGlossaryTermWindowSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: BatchedGlossaryTermWindow) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedGlossaryTermWindowValidator:
    """Runs every rule of a batched glossary term window."""

    rules: list[BatchedGlossaryTermWindowRule]

    def validate(self, item: BatchedGlossaryTermWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedGlossaryTermWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedGlossaryTermWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_glossary_term_window_validator() -> BatchedGlossaryTermWindowValidator:
    return BatchedGlossaryTermWindowValidator(
        rules=[BatchedGlossaryTermWindowTitleLengthRule(max_length=80), BatchedGlossaryTermWindowRequiredCodeRule(message="batched glossary term window needs a value"), BatchedGlossaryTermWindowAttemptsRangeRule(min=16, max=32), BatchedGlossaryTermWindowCodePrefixRule(prefix="OPS"), BatchedGlossaryTermWindowRequiredTitleRule(message="batched glossary term window needs a value"), BatchedGlossaryTermWindowSampleRateRangeRule(min=5.2, max=1727.3)],
    )


@dataclass
class BatchedGlossaryTermWindowView:
    """How screens and exports show a batched glossary term window."""

    code_text: str
    title: str
    sample_rate: str
    model_id_text: str
    null_ratio: str
    feature_name_text: str
    attempts: str
    updated_at: str
    contact_email: str
    status_label: str


def to_batched_glossary_term_window_view(item: BatchedGlossaryTermWindow) -> BatchedGlossaryTermWindowView:
    return BatchedGlossaryTermWindowView(
        code_text=item.code,
        title=truncate(item.title, 120),
        sample_rate=format(item.sample_rate, ".2f"),
        model_id_text=item.model_id,
        null_ratio=format(item.null_ratio, ".2f"),
        feature_name_text=item.feature_name,
        attempts=str(item.attempts),
        updated_at=str(item.updated_at),
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_batched_glossary_term_window_views(
    items: list[BatchedGlossaryTermWindow],
) -> list[BatchedGlossaryTermWindowView]:
    views: list[BatchedGlossaryTermWindowView] = []
    for item in items:
        views.append(to_batched_glossary_term_window_view(item))
    return views


def sum_batched_glossary_term_window_view(view: BatchedGlossaryTermWindowView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_null_ratio = float(view.null_ratio)
    parsed_attempts = int(view.attempts)
    return parsed_sample_rate + parsed_null_ratio + float(parsed_attempts)


def normalize_batched_glossary_term_window_code(code: str) -> str:
    """Puts a batched glossary term window code in its canonical BGTW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BGTW-"):
        return clean
    return f"BGTW-{clean.replace(' ', '-')}"


def batched_glossary_term_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39121.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39121.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_batched_glossary_term_window(score: float) -> str:
    """Names the band a batched glossary term window score falls in."""
    if score < 38.4:
        return "low"
    if score < 50.3:
        return "medium"
    if score < 52.1:
        return "high"
    return "elevated"
