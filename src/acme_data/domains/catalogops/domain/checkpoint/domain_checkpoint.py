"""Domain checkpoints: the record, its validation rules, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.window.domain_window import DomainWindow, domain_window_bucket
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DomainCheckpointStatus(StrEnum):
    """Where a domain checkpoint is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DomainCheckpoint:
    """One domain checkpoint, with what the planners need to act on it."""

    code: str
    name: str
    column: str
    maximum: float
    checksum: str
    country: str
    status: DomainCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainCheckpointStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DomainCheckpointStatus) -> bool:
        match self.status:
            case DomainCheckpointStatus.OPEN:
                match next_:
                    case DomainCheckpointStatus.ARCHIVED:
                        return True
                return False
            case DomainCheckpointStatus.IN_REVIEW:
                match next_:
                    case DomainCheckpointStatus.RESOLVED | DomainCheckpointStatus.ARCHIVED:
                        return True
                return False
            case DomainCheckpointStatus.RESOLVED:
                match next_:
                    case DomainCheckpointStatus.REOPENED:
                        return True
                return False
            case DomainCheckpointStatus.REOPENED:
                return next_ == DomainCheckpointStatus.ARCHIVED
        return False

    def move_to(self, next_: DomainCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return self.maximum

    def copy(self) -> DomainCheckpoint:
        return DomainCheckpoint(
            code=self.code,
            name=self.name,
            column=self.column,
            maximum=self.maximum,
            checksum=self.checksum,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_domain_checkpoint(code: str, name: str) -> DomainCheckpoint:
    """Starts a domain checkpoint in status open."""
    return DomainCheckpoint(
        code=code,
        name=name,
        column="",
        maximum=0.0,
        checksum="",
        country="",
        status=DomainCheckpointStatus.OPEN,
    )


class DomainCheckpointRule(Protocol):
    """A rule a domain checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: DomainCheckpoint) -> list[str]: ...


@dataclass
class DomainCheckpointRequiredChecksumRule:
    message: str

    def check(self, item: DomainCheckpoint) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: DomainCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainCheckpointAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: DomainCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is too long"]
        return []


@dataclass
class DomainCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: DomainCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DomainCheckpointValidator:
    """Runs every rule of a domain checkpoint."""

    rules: list[DomainCheckpointRule]

    def validate(self, item: DomainCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DomainCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_checkpoint_validator() -> DomainCheckpointValidator:
    return DomainCheckpointValidator(
        rules=[DomainCheckpointRequiredChecksumRule(message="domain checkpoint needs a value"), DomainCheckpointCodeLengthRule(max_length=120), DomainCheckpointAllowedChecksumRule(allowed=["legacy", "manual"]), DomainCheckpointCodePrefixRule(prefix="X")],
    )


@dataclass
class DomainCheckpointView:
    """How screens and exports show a domain checkpoint."""

    code: str
    name: str
    column: str
    maximum: str
    checksum: str
    country: str
    status_label: str


def to_domain_checkpoint_view(item: DomainCheckpoint) -> DomainCheckpointView:
    return DomainCheckpointView(
        code=truncate(item.code, 64),
        name=item.name,
        column=item.column,
        maximum=format(item.maximum, ".2f"),
        checksum=item.checksum,
        country=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_domain_checkpoint_views(items: list[DomainCheckpoint]) -> list[DomainCheckpointView]:
    views: list[DomainCheckpointView] = []
    for item in items:
        views.append(to_domain_checkpoint_view(item))
    return views


def sum_domain_checkpoint_view(view: DomainCheckpointView) -> float:
    parsed_maximum = float(view.maximum)
    return parsed_maximum


def probe_domain_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("domain-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def domain_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_domain_windows_for_checkpoint(items: list[DomainWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_domain_checkpoints_from_window(items: list[DomainWindow]) -> list[DomainCheckpoint]:
    out: list[DomainCheckpoint] = []
    for item in items:
        derived = new_domain_checkpoint(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def allocate_domain_checkpoint(item: DomainCheckpoint) -> str:
    return domain_window_bucket(item.measured_value())
