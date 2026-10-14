"""Capped quarantine mappings: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.notice.profile_batch import ProfileBatch, profile_batch_bucket
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedQuarantineMappingStatus(StrEnum):
    """Where a capped quarantine mapping is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CappedQuarantineMapping:
    """A capped quarantine mapping as the quarantine team keeps it."""

    code: str
    name: str
    reviewer: str
    archived: bool
    timezone: str
    score: float
    status: CappedQuarantineMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedQuarantineMappingStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CappedQuarantineMappingStatus) -> bool:
        match self.status:
            case CappedQuarantineMappingStatus.CREATED:
                match next_:
                    case CappedQuarantineMappingStatus.VALIDATED | CappedQuarantineMappingStatus.PUBLISHED:
                        return True
                return False
            case CappedQuarantineMappingStatus.VALIDATED:
                match next_:
                    case CappedQuarantineMappingStatus.RETIRED:
                        return True
                return False
            case CappedQuarantineMappingStatus.PUBLISHED:
                return next_ == CappedQuarantineMappingStatus.RETIRED
        return False

    def move_to(self, next_: CappedQuarantineMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped quarantine mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> CappedQuarantineMapping:
        return CappedQuarantineMapping(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            archived=self.archived,
            timezone=self.timezone,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_quarantine_mapping(code: str, name: str) -> CappedQuarantineMapping:
    """Starts a capped quarantine mapping in status created."""
    return CappedQuarantineMapping(
        code=code,
        name=name,
        reviewer="",
        archived=False,
        timezone="",
        score=0.0,
        status=CappedQuarantineMappingStatus.CREATED,
    )


class CappedQuarantineMappingRule(Protocol):
    """A rule a capped quarantine mapping must pass. Check returns its problems, or none."""

    def check(self, item: CappedQuarantineMapping) -> list[str]: ...


@dataclass
class CappedQuarantineMappingTimezoneLengthRule:
    max_length: int

    def check(self, item: CappedQuarantineMapping) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedQuarantineMappingAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: CappedQuarantineMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is below minimum"]
        return []


@dataclass
class CappedQuarantineMappingArchivedGuardRule:
    limit: float

    def check(self, item: CappedQuarantineMapping) -> list[str]:
        if item.archived and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while archived"]
        return []


@dataclass
class CappedQuarantineMappingCodePrefixRule:
    prefix: str

    def check(self, item: CappedQuarantineMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedQuarantineMappingRequiredTimezoneRule:
    message: str

    def check(self, item: CappedQuarantineMapping) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedQuarantineMappingRequiredCodeRule:
    message: str

    def check(self, item: CappedQuarantineMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedQuarantineMappingValidator:
    """Runs every rule of a capped quarantine mapping."""

    rules: list[CappedQuarantineMappingRule]

    def validate(self, item: CappedQuarantineMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedQuarantineMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedQuarantineMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_quarantine_mapping_validator() -> CappedQuarantineMappingValidator:
    return CappedQuarantineMappingValidator(
        rules=[CappedQuarantineMappingTimezoneLengthRule(max_length=86400), CappedQuarantineMappingAllowedTimezoneRule(allowed=["default", "batched"]), CappedQuarantineMappingArchivedGuardRule(limit=4.2), CappedQuarantineMappingCodePrefixRule(prefix="REF"), CappedQuarantineMappingRequiredTimezoneRule(message="capped quarantine mapping needs an entry"), CappedQuarantineMappingRequiredCodeRule(message="capped quarantine mapping needs this field")],
    )


class CappedQuarantineMappingAdjuster(Protocol):
    """One step of the capped quarantine mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedQuarantineMapping, value: float) -> float: ...


@dataclass
class CappedQuarantineMappingScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: CappedQuarantineMapping, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class RoundingCappedQuarantineMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedQuarantineMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameCappedQuarantineMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CappedQuarantineMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedCappedQuarantineMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedQuarantineMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedQuarantineMappingEngine:
    """Runs the capped quarantine mapping steps in order and keeps a trace of each."""

    steps: list[CappedQuarantineMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedQuarantineMapping) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedQuarantineMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_quarantine_mapping_engine(flags: Registry) -> CappedQuarantineMappingEngine:
    return CappedQuarantineMappingEngine(
        steps=[CappedQuarantineMappingScoreOffsetAdjuster(weight=1.24), RoundingCappedQuarantineMappingAdjuster(step=0.5), NameCappedQuarantineMappingAdjuster(factors={"south": 0.72}), FlaggedCappedQuarantineMappingAdjuster(flags=flags, flag="capped-quarantine-mapping-lenient", percent=9.1)],
        trace=[],
        floor=3.3,
        ceiling=67542.6,
    )


@dataclass
class CappedQuarantineMappingView:
    """How screens and exports show a capped quarantine mapping."""

    code: str
    name_text: str
    reviewer_text: str
    archived_text: str
    timezone: str
    score_text: str
    status_label: str


def to_capped_quarantine_mapping_view(item: CappedQuarantineMapping) -> CappedQuarantineMappingView:
    return CappedQuarantineMappingView(
        code=item.code,
        name_text=truncate(item.name, 40),
        reviewer_text=item.reviewer,
        archived_text=f"{item.archived}",
        timezone=item.timezone,
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_quarantine_mapping_views(items: list[CappedQuarantineMapping]) -> list[CappedQuarantineMappingView]:
    views: list[CappedQuarantineMappingView] = []
    for item in items:
        views.append(to_capped_quarantine_mapping_view(item))
    return views


def sum_capped_quarantine_mapping_view(view: CappedQuarantineMappingView) -> float:
    parsed_score = float(view.score_text)
    return parsed_score


def capped_quarantine_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def probe_capped_quarantine_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-quarantine-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_profile_batches_for_mapping(items: list[ProfileBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_capped_quarantine_mappings_from_batch(items: list[ProfileBatch]) -> list[CappedQuarantineMapping]:
    out: list[CappedQuarantineMapping] = []
    for item in items:
        derived = new_capped_quarantine_mapping(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_capped_quarantine_mapping(item: CappedQuarantineMapping) -> str:
    return profile_batch_bucket(item.measured_value())
