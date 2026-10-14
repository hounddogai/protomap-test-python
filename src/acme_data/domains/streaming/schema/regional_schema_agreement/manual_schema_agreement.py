"""Manual schema agreements: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ManualSchemaAgreementStatus(StrEnum):
    """Where a manual schema agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualSchemaAgreement:
    """A manual schema agreement as the schema team keeps it."""

    code: str
    name: str
    summary: str
    contact_email: str
    schema_version: int
    rate: float
    status: ManualSchemaAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualSchemaAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualSchemaAgreementStatus) -> bool:
        match self.status:
            case ManualSchemaAgreementStatus.NEW:
                match next_:
                    case ManualSchemaAgreementStatus.QUEUED | ManualSchemaAgreementStatus.FAILED:
                        return True
                return False
            case ManualSchemaAgreementStatus.QUEUED:
                match next_:
                    case ManualSchemaAgreementStatus.DONE | ManualSchemaAgreementStatus.FAILED:
                        return True
                return False
            case ManualSchemaAgreementStatus.RUNNING:
                return next_ == ManualSchemaAgreementStatus.DONE or next_ == ManualSchemaAgreementStatus.FAILED
            case ManualSchemaAgreementStatus.DONE:
                return next_ == ManualSchemaAgreementStatus.FAILED
        return False

    def move_to(self, next_: ManualSchemaAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual schema agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_total(self) -> float:
        return round(float(self.schema_version) - self.rate, 2)

    def copy(self) -> ManualSchemaAgreement:
        return ManualSchemaAgreement(
            code=self.code,
            name=self.name,
            summary=self.summary,
            contact_email=self.contact_email,
            schema_version=self.schema_version,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_schema_agreement(code: str, name: str) -> ManualSchemaAgreement:
    """Starts a manual schema agreement in status new."""
    return ManualSchemaAgreement(
        code=code,
        name=name,
        summary="",
        contact_email="",
        schema_version=0,
        rate=0.0,
        status=ManualSchemaAgreementStatus.NEW,
    )


class ManualSchemaAgreementRule(Protocol):
    """A rule a manual schema agreement must pass. Check returns its problems, or none."""

    def check(self, item: ManualSchemaAgreement) -> list[str]: ...


@dataclass
class ManualSchemaAgreementContactEmailLengthRule:
    max_length: int

    def check(self, item: ManualSchemaAgreement) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualSchemaAgreementRequiredContactEmailRule:
    message: str

    def check(self, item: ManualSchemaAgreement) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualSchemaAgreementAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: ManualSchemaAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is above maximum"]
        return []


@dataclass
class ManualSchemaAgreementRequiredCodeRule:
    message: str

    def check(self, item: ManualSchemaAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualSchemaAgreementCodeLengthRule:
    max_length: int

    def check(self, item: ManualSchemaAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualSchemaAgreementSummaryLengthRule:
    max_length: int

    def check(self, item: ManualSchemaAgreement) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualSchemaAgreementValidator:
    """Runs every rule of a manual schema agreement."""

    rules: list[ManualSchemaAgreementRule]

    def validate(self, item: ManualSchemaAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualSchemaAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualSchemaAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_schema_agreement_validator() -> ManualSchemaAgreementValidator:
    return ManualSchemaAgreementValidator(
        rules=[ManualSchemaAgreementContactEmailLengthRule(max_length=16), ManualSchemaAgreementRequiredContactEmailRule(message="manual schema agreement needs an entry"), ManualSchemaAgreementAllowedSummaryRule(allowed=["regional"]), ManualSchemaAgreementRequiredCodeRule(message="manual schema agreement needs an entry"), ManualSchemaAgreementCodeLengthRule(max_length=120), ManualSchemaAgreementSummaryLengthRule(max_length=32)],
    )


class ManualSchemaAgreementFactor(Protocol):
    """One step of the manual schema agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualSchemaAgreement, value: float) -> float: ...


@dataclass
class PercentManualSchemaAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualSchemaAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapManualSchemaAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualSchemaAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedManualSchemaAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualSchemaAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualSchemaAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualSchemaAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualSchemaAgreementEngine:
    """Runs the manual schema agreement steps in order and keeps a trace of each."""

    steps: list[ManualSchemaAgreementFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualSchemaAgreement) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[ManualSchemaAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_schema_agreement_engine(flags: Registry) -> ManualSchemaAgreementEngine:
    return ManualSchemaAgreementEngine(
        steps=[PercentManualSchemaAgreementAdjuster(percent=0.0), CapManualSchemaAgreementAdjuster(cap=4220.0), FlaggedManualSchemaAgreementAdjuster(flags=flags, flag="manual-schema-agreement-global", percent=-7.2), MinimumManualSchemaAgreementAdjuster(minimum=1.4)],
        trace=[],
        floor=2.0,
        ceiling=39302.5,
    )


def manual_schema_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_manual_schema_agreement_code(code: str) -> str:
    """Puts a manual schema agreement code in its canonical MSA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MSA-"):
        return clean
    return f"MSA-{clean.replace(' ', '-')}"


def manual_schema_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
