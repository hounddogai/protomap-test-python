"""Legacy domain baselines: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class LegacyDomainBaselineStatus(StrEnum):
    """Where a legacy domain baseline is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyDomainBaseline:
    """The record of a legacy domain baseline and its current status."""

    code: str
    title: str
    model_id: str
    version: int
    category: str
    created_at: int
    ends_at: int
    attempts: int
    contact_email: str
    batch_size: int
    pinned: bool
    status: LegacyDomainBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyDomainBaselineStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyDomainBaselineStatus) -> bool:
        match self.status:
            case LegacyDomainBaselineStatus.IDLE:
                return next_ == LegacyDomainBaselineStatus.READY or next_ == LegacyDomainBaselineStatus.STOPPED
            case LegacyDomainBaselineStatus.WARMING:
                return next_ == LegacyDomainBaselineStatus.STOPPED
            case LegacyDomainBaselineStatus.READY:
                match next_:
                    case LegacyDomainBaselineStatus.STOPPED:
                        return True
                return False
            case LegacyDomainBaselineStatus.DRAINING:
                match next_:
                    case LegacyDomainBaselineStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyDomainBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy domain baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_load(self) -> float:
        return round(float(self.attempts) * float(self.version), 2)

    def copy(self) -> LegacyDomainBaseline:
        return LegacyDomainBaseline(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            version=self.version,
            category=self.category,
            created_at=self.created_at,
            ends_at=self.ends_at,
            attempts=self.attempts,
            contact_email=self.contact_email,
            batch_size=self.batch_size,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_legacy_domain_baseline(code: str, title: str) -> LegacyDomainBaseline:
    """Starts a legacy domain baseline in status idle."""
    return LegacyDomainBaseline(
        code=code,
        title=title,
        model_id="",
        version=0,
        category="",
        created_at=0,
        ends_at=0,
        attempts=0,
        contact_email="",
        batch_size=0,
        pinned=False,
        status=LegacyDomainBaselineStatus.IDLE,
    )


class LegacyDomainBaselineRule(Protocol):
    """A rule a legacy domain baseline must pass. Check returns its problems, or none."""

    def check(self, item: LegacyDomainBaseline) -> list[str]: ...


@dataclass
class LegacyDomainBaselineAllowedTitleRule:
    allowed: list[str]

    def check(self, item: LegacyDomainBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is unknown"]
        return []


@dataclass
class LegacyDomainBaselineCodePrefixRule:
    prefix: str

    def check(self, item: LegacyDomainBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyDomainBaselineVersionRangeRule:
    min: int
    max: int

    def check(self, item: LegacyDomainBaseline) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class LegacyDomainBaselineValidator:
    """Runs every rule of a legacy domain baseline."""

    rules: list[LegacyDomainBaselineRule]

    def validate(self, item: LegacyDomainBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyDomainBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyDomainBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_domain_baseline_validator() -> LegacyDomainBaselineValidator:
    return LegacyDomainBaselineValidator(
        rules=[LegacyDomainBaselineAllowedTitleRule(allowed=["strict"]), LegacyDomainBaselineCodePrefixRule(prefix="REF"), LegacyDomainBaselineVersionRangeRule(min=255, max=1000)],
    )


@dataclass
class LegacyDomainBaselineView:
    """How screens and exports show a legacy domain baseline."""

    code_text: str
    title_text: str
    model_id: str
    version_text: str
    category_text: str
    created_at: str
    ends_at: str
    attempts_text: str
    contact_email: str
    batch_size: str
    pinned: str
    status_label: str


def to_legacy_domain_baseline_view(item: LegacyDomainBaseline) -> LegacyDomainBaselineView:
    return LegacyDomainBaselineView(
        code_text=item.code,
        title_text=item.title,
        model_id=item.model_id,
        version_text=str(item.version),
        category_text=item.category,
        created_at=str(item.created_at),
        ends_at=str(item.ends_at),
        attempts_text=str(item.attempts),
        contact_email=truncate(item.contact_email, 120),
        batch_size=str(item.batch_size),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_legacy_domain_baseline_views(items: list[LegacyDomainBaseline]) -> list[LegacyDomainBaselineView]:
    views: list[LegacyDomainBaselineView] = []
    for item in items:
        views.append(to_legacy_domain_baseline_view(item))
    return views


def sum_legacy_domain_baseline_view(view: LegacyDomainBaselineView) -> float:
    parsed_version = int(view.version_text)
    parsed_created_at = int(view.created_at)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_version) + float(parsed_created_at) + float(parsed_ends_at)


def legacy_domain_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.3
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_domain_baseline_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def legacy_domain_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def normalize_legacy_domain_baseline_code(code: str) -> str:
    """Puts a legacy domain baseline code in its canonical LDB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LDB-"):
        return clean
    return f"LDB-{clean.replace(' ', '-')}"
