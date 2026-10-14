"""Capped analysis snapshots: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.text import normalize


class CappedAnalysisSnapshotStatus(StrEnum):
    """Where a capped analysis snapshot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedAnalysisSnapshot:
    """The record of a capped analysis snapshot and its current status."""

    code: str
    label: str
    drift: float
    version: int
    revision: int
    checksum: str
    ratio: float
    batch_size: int
    status: CappedAnalysisSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedAnalysisSnapshotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedAnalysisSnapshotStatus) -> bool:
        match self.status:
            case CappedAnalysisSnapshotStatus.PLANNED:
                return next_ == CappedAnalysisSnapshotStatus.IN_PROGRESS or next_ == CappedAnalysisSnapshotStatus.COMPLETED
            case CappedAnalysisSnapshotStatus.SCHEDULED:
                match next_:
                    case CappedAnalysisSnapshotStatus.COMPLETED:
                        return True
                return False
            case CappedAnalysisSnapshotStatus.IN_PROGRESS:
                return next_ == CappedAnalysisSnapshotStatus.COMPLETED
            case CappedAnalysisSnapshotStatus.COMPLETED:
                match next_:
                    case CappedAnalysisSnapshotStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedAnalysisSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped analysis snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_total(self) -> float:
        return round(float(self.revision) - self.ratio, 2)

    def copy(self) -> CappedAnalysisSnapshot:
        return CappedAnalysisSnapshot(
            code=self.code,
            label=self.label,
            drift=self.drift,
            version=self.version,
            revision=self.revision,
            checksum=self.checksum,
            ratio=self.ratio,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_analysis_snapshot(code: str, label: str) -> CappedAnalysisSnapshot:
    """Starts a capped analysis snapshot in status planned."""
    return CappedAnalysisSnapshot(
        code=code,
        label=label,
        drift=0.0,
        version=0,
        revision=0,
        checksum="",
        ratio=0.0,
        batch_size=0,
        status=CappedAnalysisSnapshotStatus.PLANNED,
    )


class CappedAnalysisSnapshotRule(Protocol):
    """A rule a capped analysis snapshot must pass. Check returns its problems, or none."""

    def check(self, item: CappedAnalysisSnapshot) -> list[str]: ...


@dataclass
class CappedAnalysisSnapshotChecksumLengthRule:
    max_length: int

    def check(self, item: CappedAnalysisSnapshot) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedAnalysisSnapshotDriftRangeRule:
    min: float
    max: float

    def check(self, item: CappedAnalysisSnapshot) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class CappedAnalysisSnapshotRevisionRangeRule:
    min: int
    max: int

    def check(self, item: CappedAnalysisSnapshot) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedAnalysisSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: CappedAnalysisSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedAnalysisSnapshotRatioRangeRule:
    min: float
    max: float

    def check(self, item: CappedAnalysisSnapshot) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedAnalysisSnapshotAllowedLabelRule:
    allowed: list[str]

    def check(self, item: CappedAnalysisSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is duplicated"]
        return []


@dataclass
class CappedAnalysisSnapshotValidator:
    """Runs every rule of a capped analysis snapshot."""

    rules: list[CappedAnalysisSnapshotRule]

    def validate(self, item: CappedAnalysisSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedAnalysisSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedAnalysisSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_analysis_snapshot_validator() -> CappedAnalysisSnapshotValidator:
    return CappedAnalysisSnapshotValidator(
        rules=[CappedAnalysisSnapshotChecksumLengthRule(max_length=64), CappedAnalysisSnapshotDriftRangeRule(min=0.2, max=3735.8), CappedAnalysisSnapshotRevisionRangeRule(min=3600, max=86400), CappedAnalysisSnapshotCodeLengthRule(max_length=255), CappedAnalysisSnapshotRatioRangeRule(min=5.2, max=4108.9), CappedAnalysisSnapshotAllowedLabelRule(allowed=[])],
    )


@dataclass
class CappedAnalysisSnapshotView:
    """How screens and exports show a capped analysis snapshot."""

    code_text: str
    label: str
    drift: str
    version_text: str
    revision: str
    checksum: str
    ratio: str
    batch_size: str
    status_label: str


def to_capped_analysis_snapshot_view(item: CappedAnalysisSnapshot) -> CappedAnalysisSnapshotView:
    return CappedAnalysisSnapshotView(
        code_text=item.code,
        label=item.label,
        drift=format(item.drift, ".2f"),
        version_text=str(item.version),
        revision=str(item.revision),
        checksum=item.checksum,
        ratio=format(item.ratio, ".2f"),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_capped_analysis_snapshot_views(items: list[CappedAnalysisSnapshot]) -> list[CappedAnalysisSnapshotView]:
    views: list[CappedAnalysisSnapshotView] = []
    for item in items:
        views.append(to_capped_analysis_snapshot_view(item))
    return views


def sum_capped_analysis_snapshot_view(view: CappedAnalysisSnapshotView) -> float:
    parsed_drift = float(view.drift)
    parsed_version = int(view.version_text)
    parsed_revision = int(view.revision)
    return parsed_drift + float(parsed_version) + float(parsed_revision)


def capped_analysis_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def normalize_capped_analysis_snapshot_code(code: str) -> str:
    """Puts a capped analysis snapshot code in its canonical CAS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CAS-"):
        return clean
    return f"CAS-{clean.replace(' ', '-')}"


def classify_capped_analysis_snapshot(score: float) -> str:
    """Names the band a capped analysis snapshot score falls in."""
    if score < 58.6:
        return "medium"
    if score < 97.8:
        return "elevated"
    return "ok"
