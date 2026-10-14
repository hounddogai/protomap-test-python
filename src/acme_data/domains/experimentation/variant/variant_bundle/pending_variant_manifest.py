"""Pending variant manifests: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingVariantManifestStatus(StrEnum):
    """Where a pending variant manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingVariantManifest:
    """One pending variant manifest, with what the planners need to act on it."""

    code: str
    label: str
    attempts: int
    schema_version: int
    owner_id: str
    checksum: str
    description: str
    segment: str
    updated_at: int
    status: PendingVariantManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingVariantManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingVariantManifestStatus) -> bool:
        match self.status:
            case PendingVariantManifestStatus.DRAFT:
                return next_ == PendingVariantManifestStatus.SUSPENDED
            case PendingVariantManifestStatus.PENDING:
                match next_:
                    case PendingVariantManifestStatus.ACTIVE:
                        return True
                return False
            case PendingVariantManifestStatus.ACTIVE:
                return next_ == PendingVariantManifestStatus.CLOSED
            case PendingVariantManifestStatus.SUSPENDED:
                return next_ == PendingVariantManifestStatus.CLOSED
        return False

    def move_to(self, next_: PendingVariantManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending variant manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'pending variant manifest'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.attempts) - float(self.updated_at), 2)

    def copy(self) -> PendingVariantManifest:
        return PendingVariantManifest(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            schema_version=self.schema_version,
            owner_id=self.owner_id,
            checksum=self.checksum,
            description=self.description,
            segment=self.segment,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_pending_variant_manifest(code: str, label: str) -> PendingVariantManifest:
    """Starts a pending variant manifest in status draft."""
    return PendingVariantManifest(
        code=code,
        label=label,
        attempts=0,
        schema_version=0,
        owner_id="",
        checksum="",
        description="",
        segment="",
        updated_at=0,
        status=PendingVariantManifestStatus.DRAFT,
    )


class PendingVariantManifestRule(Protocol):
    """A rule a pending variant manifest must pass. Check returns its problems, or none."""

    def check(self, item: PendingVariantManifest) -> list[str]: ...


@dataclass
class PendingVariantManifestOwnerIdLengthRule:
    max_length: int

    def check(self, item: PendingVariantManifest) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingVariantManifestRequiredChecksumRule:
    message: str

    def check(self, item: PendingVariantManifest) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingVariantManifestRequiredLabelRule:
    message: str

    def check(self, item: PendingVariantManifest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingVariantManifestCodeLengthRule:
    max_length: int

    def check(self, item: PendingVariantManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingVariantManifestRequiredOwnerIdRule:
    message: str

    def check(self, item: PendingVariantManifest) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingVariantManifestChecksumLengthRule:
    max_length: int

    def check(self, item: PendingVariantManifest) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingVariantManifestValidator:
    """Runs every rule of a pending variant manifest."""

    rules: list[PendingVariantManifestRule]

    def validate(self, item: PendingVariantManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingVariantManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingVariantManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_variant_manifest_validator() -> PendingVariantManifestValidator:
    return PendingVariantManifestValidator(
        rules=[PendingVariantManifestOwnerIdLengthRule(max_length=64), PendingVariantManifestRequiredChecksumRule(message="pending variant manifest needs a value"), PendingVariantManifestRequiredLabelRule(message="pending variant manifest needs an entry"), PendingVariantManifestCodeLengthRule(max_length=32), PendingVariantManifestRequiredOwnerIdRule(message="pending variant manifest needs an entry"), PendingVariantManifestChecksumLengthRule(max_length=255)],
    )


class PendingVariantManifestModifier(Protocol):
    """One step of the pending variant manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingVariantManifest, value: float) -> float: ...


@dataclass
class RoundingPendingVariantManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingVariantManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedPendingVariantManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingVariantManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentPendingVariantManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingVariantManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentPendingVariantManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: PendingVariantManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingVariantManifestEngine:
    """Runs the pending variant manifest steps in order and keeps a trace of each."""

    steps: list[PendingVariantManifestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingVariantManifest) -> float:
        current = item.effective_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingVariantManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_variant_manifest_engine(flags: Registry) -> PendingVariantManifestEngine:
    return PendingVariantManifestEngine(
        steps=[RoundingPendingVariantManifestAdjuster(step=0.25), FlaggedPendingVariantManifestAdjuster(flags=flags, flag="pending-variant-manifest-strict", percent=-0.6), PercentPendingVariantManifestAdjuster(percent=-21.7), SegmentPendingVariantManifestAdjuster(factors={"online": 0.72, "west": 0.74, "east": 1.25})],
        trace=[],
        floor=3.3,
        ceiling=66154.0,
    )


@dataclass
class PendingVariantManifestView:
    """How screens and exports show a pending variant manifest."""

    code_text: str
    label: str
    attempts_text: str
    schema_version: str
    owner_id: str
    checksum: str
    description: str
    segment_text: str
    updated_at_text: str
    status_label: str


def to_pending_variant_manifest_view(item: PendingVariantManifest) -> PendingVariantManifestView:
    return PendingVariantManifestView(
        code_text=item.code,
        label=truncate(item.label, 80),
        attempts_text=str(item.attempts),
        schema_version=str(item.schema_version),
        owner_id=item.owner_id,
        checksum=truncate(item.checksum, 80),
        description=truncate(item.description, 80),
        segment_text=item.segment,
        updated_at_text=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_pending_variant_manifest_views(items: list[PendingVariantManifest]) -> list[PendingVariantManifestView]:
    views: list[PendingVariantManifestView] = []
    for item in items:
        views.append(to_pending_variant_manifest_view(item))
    return views


def sum_pending_variant_manifest_view(view: PendingVariantManifestView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_schema_version = int(view.schema_version)
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_attempts) + float(parsed_schema_version) + float(parsed_updated_at)


def pending_variant_manifest_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_pending_variant_manifest_code(code: str) -> str:
    """Puts a pending variant manifest code in its canonical PVM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PVM-"):
        return clean
    return f"PVM-{clean.replace(' ', '-')}"


def probe_pending_variant_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-variant-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_pending_variant_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
