"""Default cursor preferences: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.manifests.cursor_manifest import CursorManifest
from acme_data.domains.ingestion.cursor.manifests.strict_cursor_override import strict_cursor_override_weight
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultCursorPreferenceStatus(StrEnum):
    """Where a default cursor preference is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultCursorPreference:
    """A default cursor preference. Its code is unique within a tenant."""

    code: str
    name: str
    model_id: str
    grace_days: int
    row_count: int
    bytes_scanned: int
    description: str
    status: DefaultCursorPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultCursorPreferenceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultCursorPreferenceStatus) -> bool:
        match self.status:
            case DefaultCursorPreferenceStatus.PROPOSED:
                return next_ == DefaultCursorPreferenceStatus.WITHDRAWN
            case DefaultCursorPreferenceStatus.APPROVED:
                match next_:
                    case DefaultCursorPreferenceStatus.REJECTED | DefaultCursorPreferenceStatus.WITHDRAWN:
                        return True
                return False
            case DefaultCursorPreferenceStatus.REJECTED:
                return next_ == DefaultCursorPreferenceStatus.WITHDRAWN
        return False

    def move_to(self, next_: DefaultCursorPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default cursor preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_load(self) -> float:
        return round(float(self.bytes_scanned) * float(self.grace_days), 2)

    def copy(self) -> DefaultCursorPreference:
        return DefaultCursorPreference(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            grace_days=self.grace_days,
            row_count=self.row_count,
            bytes_scanned=self.bytes_scanned,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_cursor_preference(code: str, name: str) -> DefaultCursorPreference:
    """Starts a default cursor preference in status proposed."""
    return DefaultCursorPreference(
        code=code,
        name=name,
        model_id="",
        grace_days=0,
        row_count=0,
        bytes_scanned=0,
        description="",
        status=DefaultCursorPreferenceStatus.PROPOSED,
    )


class DefaultCursorPreferenceRule(Protocol):
    """A rule a default cursor preference must pass. Check returns its problems, or none."""

    def check(self, item: DefaultCursorPreference) -> list[str]: ...


@dataclass
class DefaultCursorPreferenceRequiredModelIdRule:
    message: str

    def check(self, item: DefaultCursorPreference) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCursorPreferenceRequiredNameRule:
    message: str

    def check(self, item: DefaultCursorPreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCursorPreferenceGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: DefaultCursorPreference) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class DefaultCursorPreferenceRequiredCodeRule:
    message: str

    def check(self, item: DefaultCursorPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCursorPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: DefaultCursorPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultCursorPreferenceValidator:
    """Runs every rule of a default cursor preference."""

    rules: list[DefaultCursorPreferenceRule]

    def validate(self, item: DefaultCursorPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultCursorPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultCursorPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_cursor_preference_validator() -> DefaultCursorPreferenceValidator:
    return DefaultCursorPreferenceValidator(
        rules=[DefaultCursorPreferenceRequiredModelIdRule(message="default cursor preference needs an entry"), DefaultCursorPreferenceRequiredNameRule(message="default cursor preference needs an entry"), DefaultCursorPreferenceGraceDaysRangeRule(min=80, max=120), DefaultCursorPreferenceRequiredCodeRule(message="default cursor preference needs this field"), DefaultCursorPreferenceCodePrefixRule(prefix="X")],
    )


class DefaultCursorPreferenceAdjuster(Protocol):
    """One step of the default cursor preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultCursorPreference, value: float) -> float: ...


@dataclass
class MinimumDefaultCursorPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultCursorPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapDefaultCursorPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultCursorPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedDefaultCursorPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultCursorPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultCursorPreferenceBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: DefaultCursorPreference, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class RoundingDefaultCursorPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultCursorPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultCursorPreferenceEngine:
    """Runs the default cursor preference steps in order and keeps a trace of each."""

    steps: list[DefaultCursorPreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultCursorPreference) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[DefaultCursorPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_cursor_preference_engine(flags: Registry) -> DefaultCursorPreferenceEngine:
    return DefaultCursorPreferenceEngine(
        steps=[MinimumDefaultCursorPreferenceAdjuster(minimum=43.7), CapDefaultCursorPreferenceAdjuster(cap=3477.0), FlaggedDefaultCursorPreferenceAdjuster(flags=flags, flag="default-cursor-preference-capped", percent=-3.4), DefaultCursorPreferenceBytesScannedOffsetAdjuster(weight=1.58), RoundingDefaultCursorPreferenceAdjuster(step=1.0)],
        trace=[],
        floor=1.7,
        ceiling=68301.6,
    )


def merge_default_cursor_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_default_cursor_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-cursor-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_cursor_manifests_for_preference(items: list[CursorManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_default_cursor_preferences_from_manifest(items: list[CursorManifest]) -> list[DefaultCursorPreference]:
    out: list[DefaultCursorPreference] = []
    for item in items:
        derived = new_default_cursor_preference(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def balance_default_cursor_preference(item: DefaultCursorPreference) -> float:
    return strict_cursor_override_weight(3, True)
