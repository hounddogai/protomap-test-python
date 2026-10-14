"""Manual analysis notices: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualAnalysisNoticeStatus(StrEnum):
    """Where a manual analysis notice is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualAnalysisNotice:
    """One manual analysis notice, with what the planners need to act on it."""

    code: str
    label: str
    owner_team: str
    attributes: dict[str, str]
    accuracy: float
    external_ref: str
    job_id: str
    updated_at: int
    status: ManualAnalysisNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualAnalysisNoticeStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualAnalysisNoticeStatus) -> bool:
        match self.status:
            case ManualAnalysisNoticeStatus.REQUESTED:
                return next_ == ManualAnalysisNoticeStatus.REVOKED
            case ManualAnalysisNoticeStatus.GRANTED:
                return next_ == ManualAnalysisNoticeStatus.EXPIRED
            case ManualAnalysisNoticeStatus.REVOKED:
                match next_:
                    case ManualAnalysisNoticeStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualAnalysisNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual analysis notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_exposure(self) -> float:
        return round(self.accuracy * float(self.updated_at), 2)

    def copy(self) -> ManualAnalysisNotice:
        return ManualAnalysisNotice(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            attributes=self.attributes,
            accuracy=self.accuracy,
            external_ref=self.external_ref,
            job_id=self.job_id,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_manual_analysis_notice(code: str, label: str) -> ManualAnalysisNotice:
    """Starts a manual analysis notice in status requested."""
    return ManualAnalysisNotice(
        code=code,
        label=label,
        owner_team="",
        attributes={},
        accuracy=0.0,
        external_ref="",
        job_id="",
        updated_at=0,
        status=ManualAnalysisNoticeStatus.REQUESTED,
    )


class ManualAnalysisNoticeRule(Protocol):
    """A rule a manual analysis notice must pass. Check returns its problems, or none."""

    def check(self, item: ManualAnalysisNotice) -> list[str]: ...


@dataclass
class ManualAnalysisNoticeAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ManualAnalysisNotice) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualAnalysisNoticeExternalRefLengthRule:
    max_length: int

    def check(self, item: ManualAnalysisNotice) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualAnalysisNoticeCodePrefixRule:
    prefix: str

    def check(self, item: ManualAnalysisNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualAnalysisNoticeAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: ManualAnalysisNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is not allowed"]
        return []


@dataclass
class ManualAnalysisNoticeRequiredLabelRule:
    message: str

    def check(self, item: ManualAnalysisNotice) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualAnalysisNoticeRequiredExternalRefRule:
    message: str

    def check(self, item: ManualAnalysisNotice) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualAnalysisNoticeValidator:
    """Runs every rule of a manual analysis notice."""

    rules: list[ManualAnalysisNoticeRule]

    def validate(self, item: ManualAnalysisNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualAnalysisNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualAnalysisNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_analysis_notice_validator() -> ManualAnalysisNoticeValidator:
    return ManualAnalysisNoticeValidator(
        rules=[ManualAnalysisNoticeAccuracyRangeRule(min=5.0, max=4610.7), ManualAnalysisNoticeExternalRefLengthRule(max_length=120), ManualAnalysisNoticeCodePrefixRule(prefix="REF"), ManualAnalysisNoticeAllowedOwnerTeamRule(allowed=["default", "scheduled"]), ManualAnalysisNoticeRequiredLabelRule(message="manual analysis notice needs a value"), ManualAnalysisNoticeRequiredExternalRefRule(message="manual analysis notice needs an entry")],
    )


@dataclass
class ManualAnalysisNoticeView:
    """How screens and exports show a manual analysis notice."""

    code_text: str
    label_text: str
    owner_team: str
    accuracy_text: str
    external_ref_text: str
    job_id_text: str
    updated_at: str
    status_label: str


def to_manual_analysis_notice_view(item: ManualAnalysisNotice) -> ManualAnalysisNoticeView:
    return ManualAnalysisNoticeView(
        code_text=item.code,
        label_text=item.label,
        owner_team=item.owner_team,
        accuracy_text=format(item.accuracy, ".2f"),
        external_ref_text=item.external_ref,
        job_id_text=item.job_id,
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_manual_analysis_notice_views(items: list[ManualAnalysisNotice]) -> list[ManualAnalysisNoticeView]:
    views: list[ManualAnalysisNoticeView] = []
    for item in items:
        views.append(to_manual_analysis_notice_view(item))
    return views


def sum_manual_analysis_notice_view(view: ManualAnalysisNoticeView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    parsed_updated_at = int(view.updated_at)
    return parsed_accuracy + float(parsed_updated_at)


def merge_manual_analysis_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_manual_analysis_notice_code(code: str) -> str:
    """Puts a manual analysis notice code in its canonical MAN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MAN-"):
        return clean
    return f"MAN-{clean.replace(' ', '-')}"


def probe_manual_analysis_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-analysis-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_manual_analysis_notice(score: float) -> str:
    """Names the band a manual analysis notice score falls in."""
    if score < 29.0:
        return "watch"
    if score < 34.9:
        return "low"
    if score < 83.9:
        return "critical"
    return "medium"
