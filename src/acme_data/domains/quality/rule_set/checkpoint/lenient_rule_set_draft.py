"""Lenient rule set drafts: the record, its validation rules, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientRuleSetDraftStatus(StrEnum):
    """Where a lenient rule set draft is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientRuleSetDraft:
    """A lenient rule set draft as the rule set team keeps it."""

    code: str
    label: str
    region: str
    sample_rate: float
    model_id: str
    duration_minutes: int
    attributes: dict[str, str]
    starts_at: int
    ends_at: int
    status: LenientRuleSetDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientRuleSetDraftStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientRuleSetDraftStatus) -> bool:
        match self.status:
            case LenientRuleSetDraftStatus.DRAFT:
                return next_ == LenientRuleSetDraftStatus.ACTIVE
            case LenientRuleSetDraftStatus.PENDING:
                match next_:
                    case LenientRuleSetDraftStatus.SUSPENDED | LenientRuleSetDraftStatus.CLOSED:
                        return True
                return False
            case LenientRuleSetDraftStatus.ACTIVE:
                match next_:
                    case LenientRuleSetDraftStatus.SUSPENDED | LenientRuleSetDraftStatus.CLOSED:
                        return True
                return False
            case LenientRuleSetDraftStatus.SUSPENDED:
                match next_:
                    case LenientRuleSetDraftStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientRuleSetDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient rule set draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_value(self) -> float:
        return round(self.sample_rate - float(self.duration_minutes), 2)

    def copy(self) -> LenientRuleSetDraft:
        return LenientRuleSetDraft(
            code=self.code,
            label=self.label,
            region=self.region,
            sample_rate=self.sample_rate,
            model_id=self.model_id,
            duration_minutes=self.duration_minutes,
            attributes=self.attributes,
            starts_at=self.starts_at,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_lenient_rule_set_draft(code: str, label: str) -> LenientRuleSetDraft:
    """Starts a lenient rule set draft in status draft."""
    return LenientRuleSetDraft(
        code=code,
        label=label,
        region="",
        sample_rate=0.0,
        model_id="",
        duration_minutes=0,
        attributes={},
        starts_at=0,
        ends_at=0,
        status=LenientRuleSetDraftStatus.DRAFT,
    )


class LenientRuleSetDraftRule(Protocol):
    """A rule a lenient rule set draft must pass. Check returns its problems, or none."""

    def check(self, item: LenientRuleSetDraft) -> list[str]: ...


@dataclass
class LenientRuleSetDraftRequiredModelIdRule:
    message: str

    def check(self, item: LenientRuleSetDraft) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRuleSetDraftModelIdLengthRule:
    max_length: int

    def check(self, item: LenientRuleSetDraft) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientRuleSetDraftCodeLengthRule:
    max_length: int

    def check(self, item: LenientRuleSetDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientRuleSetDraftCodePrefixRule:
    prefix: str

    def check(self, item: LenientRuleSetDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientRuleSetDraftStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientRuleSetDraft) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class LenientRuleSetDraftValidator:
    """Runs every rule of a lenient rule set draft."""

    rules: list[LenientRuleSetDraftRule]

    def validate(self, item: LenientRuleSetDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientRuleSetDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientRuleSetDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_rule_set_draft_validator() -> LenientRuleSetDraftValidator:
    return LenientRuleSetDraftValidator(
        rules=[LenientRuleSetDraftRequiredModelIdRule(message="lenient rule set draft needs this field"), LenientRuleSetDraftModelIdLengthRule(max_length=255), LenientRuleSetDraftCodeLengthRule(max_length=3600), LenientRuleSetDraftCodePrefixRule(prefix="OPS"), LenientRuleSetDraftStartsAtRangeRule(min=32, max=80)],
    )


def classify_lenient_rule_set_draft(score: float) -> str:
    """Names the band a lenient rule set draft score falls in."""
    if score < 53.0:
        return "ok"
    if score < 65.7:
        return "medium"
    if score < 68.6:
        return "minimal"
    return "low"


def probe_lenient_rule_set_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-rule-set-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
