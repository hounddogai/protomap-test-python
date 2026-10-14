"""Legacy evaluation assignments: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LegacyEvaluationAssignmentStatus(StrEnum):
    """Where a legacy evaluation assignment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyEvaluationAssignment:
    """A legacy evaluation assignment as the evaluation team keeps it."""

    code: str
    name: str
    discount: float
    drift: float
    revision: int
    capacity: int
    job_id: str
    score: float
    segment: str
    owner_id: str
    status: LegacyEvaluationAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyEvaluationAssignmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyEvaluationAssignmentStatus) -> bool:
        match self.status:
            case LegacyEvaluationAssignmentStatus.PLANNED:
                match next_:
                    case LegacyEvaluationAssignmentStatus.IN_PROGRESS:
                        return True
                return False
            case LegacyEvaluationAssignmentStatus.SCHEDULED:
                return next_ == LegacyEvaluationAssignmentStatus.COMPLETED
            case LegacyEvaluationAssignmentStatus.IN_PROGRESS:
                return next_ == LegacyEvaluationAssignmentStatus.COMPLETED or next_ == LegacyEvaluationAssignmentStatus.CANCELLED
            case LegacyEvaluationAssignmentStatus.COMPLETED:
                match next_:
                    case LegacyEvaluationAssignmentStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyEvaluationAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy evaluation assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_volume(self) -> float:
        return round(float(self.capacity) + self.drift, 2)

    def copy(self) -> LegacyEvaluationAssignment:
        return LegacyEvaluationAssignment(
            code=self.code,
            name=self.name,
            discount=self.discount,
            drift=self.drift,
            revision=self.revision,
            capacity=self.capacity,
            job_id=self.job_id,
            score=self.score,
            segment=self.segment,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_legacy_evaluation_assignment(code: str, name: str) -> LegacyEvaluationAssignment:
    """Starts a legacy evaluation assignment in status planned."""
    return LegacyEvaluationAssignment(
        code=code,
        name=name,
        discount=0.0,
        drift=0.0,
        revision=0,
        capacity=0,
        job_id="",
        score=0.0,
        segment="",
        owner_id="",
        status=LegacyEvaluationAssignmentStatus.PLANNED,
    )


class LegacyEvaluationAssignmentRule(Protocol):
    """A rule a legacy evaluation assignment must pass. Check returns its problems, or none."""

    def check(self, item: LegacyEvaluationAssignment) -> list[str]: ...


@dataclass
class LegacyEvaluationAssignmentRequiredJobIdRule:
    message: str

    def check(self, item: LegacyEvaluationAssignment) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyEvaluationAssignmentJobIdLengthRule:
    max_length: int

    def check(self, item: LegacyEvaluationAssignment) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyEvaluationAssignmentDriftRangeRule:
    min: float
    max: float

    def check(self, item: LegacyEvaluationAssignment) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class LegacyEvaluationAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: LegacyEvaluationAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyEvaluationAssignmentRequiredSegmentRule:
    message: str

    def check(self, item: LegacyEvaluationAssignment) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyEvaluationAssignmentRequiredNameRule:
    message: str

    def check(self, item: LegacyEvaluationAssignment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyEvaluationAssignmentValidator:
    """Runs every rule of a legacy evaluation assignment."""

    rules: list[LegacyEvaluationAssignmentRule]

    def validate(self, item: LegacyEvaluationAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyEvaluationAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyEvaluationAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_evaluation_assignment_validator() -> LegacyEvaluationAssignmentValidator:
    return LegacyEvaluationAssignmentValidator(
        rules=[LegacyEvaluationAssignmentRequiredJobIdRule(message="legacy evaluation assignment needs a value"), LegacyEvaluationAssignmentJobIdLengthRule(max_length=16), LegacyEvaluationAssignmentDriftRangeRule(min=9.5, max=4553.8), LegacyEvaluationAssignmentCodePrefixRule(prefix="Q"), LegacyEvaluationAssignmentRequiredSegmentRule(message="legacy evaluation assignment needs an entry"), LegacyEvaluationAssignmentRequiredNameRule(message="legacy evaluation assignment needs a value")],
    )


@dataclass
class LegacyEvaluationAssignmentView:
    """How screens and exports show a legacy evaluation assignment."""

    code_text: str
    name_text: str
    discount: str
    drift: str
    revision: str
    capacity: str
    job_id: str
    score: str
    segment: str
    owner_id: str
    status_label: str


def to_legacy_evaluation_assignment_view(item: LegacyEvaluationAssignment) -> LegacyEvaluationAssignmentView:
    return LegacyEvaluationAssignmentView(
        code_text=item.code,
        name_text=item.name,
        discount=format(item.discount, ".2f"),
        drift=format(item.drift, ".2f"),
        revision=str(item.revision),
        capacity=str(item.capacity),
        job_id=item.job_id,
        score=format(item.score, ".2f"),
        segment=truncate(item.segment, 120),
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_evaluation_assignment_views(
    items: list[LegacyEvaluationAssignment],
) -> list[LegacyEvaluationAssignmentView]:
    views: list[LegacyEvaluationAssignmentView] = []
    for item in items:
        views.append(to_legacy_evaluation_assignment_view(item))
    return views


def sum_legacy_evaluation_assignment_view(view: LegacyEvaluationAssignmentView) -> float:
    parsed_discount = float(view.discount)
    parsed_drift = float(view.drift)
    parsed_revision = int(view.revision)
    return parsed_discount + parsed_drift + float(parsed_revision)


def normalize_legacy_evaluation_assignment_code(code: str) -> str:
    """Puts a legacy evaluation assignment code in its canonical LEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LEA-"):
        return clean
    return f"LEA-{clean.replace(' ', '-')}"


def probe_legacy_evaluation_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-evaluation-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_legacy_evaluation_assignment(score: float) -> str:
    """Names the band a legacy evaluation assignment score falls in."""
    if score < 43.4:
        return "elevated"
    if score < 44.7:
        return "medium"
    if score < 56.5:
        return "watch"
    if score < 69.2:
        return "minimal"
    return "critical"
