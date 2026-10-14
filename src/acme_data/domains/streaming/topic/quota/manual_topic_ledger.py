"""Manual topic ledgers: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ManualTopicLedgerStatus(StrEnum):
    """Where a manual topic ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualTopicLedger:
    """The record of a manual topic ledger and its current status."""

    code: str
    name: str
    version: int
    priority: int
    tags: list[str]
    unit: str
    status: ManualTopicLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualTopicLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualTopicLedgerStatus) -> bool:
        match self.status:
            case ManualTopicLedgerStatus.DRAFT:
                return next_ == ManualTopicLedgerStatus.PENDING
            case ManualTopicLedgerStatus.PENDING:
                match next_:
                    case ManualTopicLedgerStatus.CLOSED:
                        return True
                return False
            case ManualTopicLedgerStatus.ACTIVE:
                match next_:
                    case ManualTopicLedgerStatus.SUSPENDED:
                        return True
                return False
            case ManualTopicLedgerStatus.SUSPENDED:
                return next_ == ManualTopicLedgerStatus.CLOSED
        return False

    def move_to(self, next_: ManualTopicLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual topic ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_volume(self) -> float:
        return round(float(self.version) * float(self.priority), 2)

    def copy(self) -> ManualTopicLedger:
        return ManualTopicLedger(
            code=self.code,
            name=self.name,
            version=self.version,
            priority=self.priority,
            tags=self.tags,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_manual_topic_ledger(code: str, name: str) -> ManualTopicLedger:
    """Starts a manual topic ledger in status draft."""
    return ManualTopicLedger(
        code=code,
        name=name,
        version=0,
        priority=0,
        tags=[],
        unit="",
        status=ManualTopicLedgerStatus.DRAFT,
    )


class ManualTopicLedgerRule(Protocol):
    """A rule a manual topic ledger must pass. Check returns its problems, or none."""

    def check(self, item: ManualTopicLedger) -> list[str]: ...


@dataclass
class ManualTopicLedgerAllowedUnitRule:
    allowed: list[str]

    def check(self, item: ManualTopicLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is not allowed"]
        return []


@dataclass
class ManualTopicLedgerVersionRangeRule:
    min: int
    max: int

    def check(self, item: ManualTopicLedger) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualTopicLedgerCodePrefixRule:
    prefix: str

    def check(self, item: ManualTopicLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualTopicLedgerRequiredUnitRule:
    message: str

    def check(self, item: ManualTopicLedger) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualTopicLedgerValidator:
    """Runs every rule of a manual topic ledger."""

    rules: list[ManualTopicLedgerRule]

    def validate(self, item: ManualTopicLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualTopicLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualTopicLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_topic_ledger_validator() -> ManualTopicLedgerValidator:
    return ManualTopicLedgerValidator(
        rules=[ManualTopicLedgerAllowedUnitRule(allowed=["rolling", "legacy"]), ManualTopicLedgerVersionRangeRule(min=255, max=1000), ManualTopicLedgerCodePrefixRule(prefix="REF"), ManualTopicLedgerRequiredUnitRule(message="manual topic ledger needs an entry")],
    )


@dataclass
class ManualTopicLedgerView:
    """How screens and exports show a manual topic ledger."""

    code: str
    name: str
    version_text: str
    priority: str
    unit: str
    status_label: str


def to_manual_topic_ledger_view(item: ManualTopicLedger) -> ManualTopicLedgerView:
    return ManualTopicLedgerView(
        code=truncate(item.code, 64),
        name=item.name,
        version_text=str(item.version),
        priority=str(item.priority),
        unit=truncate(item.unit, 64),
        status_label=f"{item.status}".upper(),
    )


def to_manual_topic_ledger_views(items: list[ManualTopicLedger]) -> list[ManualTopicLedgerView]:
    views: list[ManualTopicLedgerView] = []
    for item in items:
        views.append(to_manual_topic_ledger_view(item))
    return views


def sum_manual_topic_ledger_view(view: ManualTopicLedgerView) -> float:
    parsed_version = int(view.version_text)
    parsed_priority = int(view.priority)
    return float(parsed_version) + float(parsed_priority)


def merge_manual_topic_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_manual_topic_ledger(score: float) -> str:
    """Names the band a manual topic ledger score falls in."""
    if score < 22.7:
        return "ok"
    if score < 28.5:
        return "watch"
    if score < 62.3:
        return "minimal"
    return "medium"


def manual_topic_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def manual_topic_ledger_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
