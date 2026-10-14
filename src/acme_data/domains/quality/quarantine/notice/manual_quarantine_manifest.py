"""Manual quarantine manifests: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class ManualQuarantineManifestStatus(StrEnum):
    """Where a manual quarantine manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualQuarantineManifest:
    """One manual quarantine manifest, with what the planners need to act on it."""

    code: str
    title: str
    tags: list[str]
    locale: str
    ceiling: float
    created_at: int
    status: ManualQuarantineManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualQuarantineManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualQuarantineManifestStatus) -> bool:
        match self.status:
            case ManualQuarantineManifestStatus.DRAFT:
                return next_ == ManualQuarantineManifestStatus.SUSPENDED or next_ == ManualQuarantineManifestStatus.CLOSED
            case ManualQuarantineManifestStatus.PENDING:
                return next_ == ManualQuarantineManifestStatus.ACTIVE
            case ManualQuarantineManifestStatus.ACTIVE:
                return next_ == ManualQuarantineManifestStatus.SUSPENDED or next_ == ManualQuarantineManifestStatus.CLOSED
            case ManualQuarantineManifestStatus.SUSPENDED:
                match next_:
                    case ManualQuarantineManifestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualQuarantineManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual quarantine manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'manual quarantine manifest'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_total(self) -> float:
        return round(self.ceiling * float(self.created_at), 2)

    def copy(self) -> ManualQuarantineManifest:
        return ManualQuarantineManifest(
            code=self.code,
            title=self.title,
            tags=self.tags,
            locale=self.locale,
            ceiling=self.ceiling,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_manual_quarantine_manifest(code: str, title: str) -> ManualQuarantineManifest:
    """Starts a manual quarantine manifest in status draft."""
    return ManualQuarantineManifest(
        code=code,
        title=title,
        tags=[],
        locale="",
        ceiling=0.0,
        created_at=0,
        status=ManualQuarantineManifestStatus.DRAFT,
    )


class ManualQuarantineManifestRule(Protocol):
    """A rule a manual quarantine manifest must pass. Check returns its problems, or none."""

    def check(self, item: ManualQuarantineManifest) -> list[str]: ...


@dataclass
class ManualQuarantineManifestTitleLengthRule:
    max_length: int

    def check(self, item: ManualQuarantineManifest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualQuarantineManifestRequiredTitleRule:
    message: str

    def check(self, item: ManualQuarantineManifest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualQuarantineManifestRequiredLocaleRule:
    message: str

    def check(self, item: ManualQuarantineManifest) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualQuarantineManifestCodePrefixRule:
    prefix: str

    def check(self, item: ManualQuarantineManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualQuarantineManifestValidator:
    """Runs every rule of a manual quarantine manifest."""

    rules: list[ManualQuarantineManifestRule]

    def validate(self, item: ManualQuarantineManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualQuarantineManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualQuarantineManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_quarantine_manifest_validator() -> ManualQuarantineManifestValidator:
    return ManualQuarantineManifestValidator(
        rules=[ManualQuarantineManifestTitleLengthRule(max_length=120), ManualQuarantineManifestRequiredTitleRule(message="manual quarantine manifest needs a value"), ManualQuarantineManifestRequiredLocaleRule(message="manual quarantine manifest needs an entry"), ManualQuarantineManifestCodePrefixRule(prefix="REF")],
    )


@dataclass
class ManualQuarantineManifestView:
    """How screens and exports show a manual quarantine manifest."""

    code: str
    title_text: str
    locale_text: str
    ceiling: str
    created_at: str
    status_label: str


def to_manual_quarantine_manifest_view(item: ManualQuarantineManifest) -> ManualQuarantineManifestView:
    return ManualQuarantineManifestView(
        code=truncate(item.code, 120),
        title_text=item.title,
        locale_text=item.locale,
        ceiling=format(item.ceiling, ".2f"),
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_manual_quarantine_manifest_views(
    items: list[ManualQuarantineManifest],
) -> list[ManualQuarantineManifestView]:
    views: list[ManualQuarantineManifestView] = []
    for item in items:
        views.append(to_manual_quarantine_manifest_view(item))
    return views


def sum_manual_quarantine_manifest_view(view: ManualQuarantineManifestView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_created_at = int(view.created_at)
    return parsed_ceiling + float(parsed_created_at)


def classify_manual_quarantine_manifest(score: float) -> str:
    """Names the band a manual quarantine manifest score falls in."""
    if score < 38.3:
        return "minimal"
    if score < 49.9:
        return "high"
    if score < 73.0:
        return "ok"
    if score < 92.0:
        return "watch"
    return "elevated"


def manual_quarantine_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.11
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
