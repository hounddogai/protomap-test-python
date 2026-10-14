"""Access request cycles: the record, its validation rules, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.score.audit_template import AuditTemplate
from acme_data.domains.governance.audit.score.pending_audit_entry import normalize_pending_audit_entry_code
from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize, truncate


class AccessRequestCycleStatus(StrEnum):
    """Where a access request cycle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AccessRequestCycle:
    """A access request cycle. Its code is unique within a tenant."""

    code: str
    title: str
    job_id: str
    ratio: float
    score: float
    amount: float
    status: AccessRequestCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestCycleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestCycleStatus) -> bool:
        match self.status:
            case AccessRequestCycleStatus.CREATED:
                match next_:
                    case AccessRequestCycleStatus.PUBLISHED | AccessRequestCycleStatus.RETIRED:
                        return True
                return False
            case AccessRequestCycleStatus.VALIDATED:
                return next_ == AccessRequestCycleStatus.PUBLISHED or next_ == AccessRequestCycleStatus.RETIRED
            case AccessRequestCycleStatus.PUBLISHED:
                match next_:
                    case AccessRequestCycleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AccessRequestCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_volume(self) -> float:
        return round(self.amount + self.score, 2)

    def copy(self) -> AccessRequestCycle:
        return AccessRequestCycle(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            ratio=self.ratio,
            score=self.score,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_access_request_cycle(code: str, title: str) -> AccessRequestCycle:
    """Starts a access request cycle in status created."""
    return AccessRequestCycle(
        code=code,
        title=title,
        job_id="",
        ratio=0.0,
        score=0.0,
        amount=0.0,
        status=AccessRequestCycleStatus.CREATED,
    )


class AccessRequestCycleRule(Protocol):
    """A rule a access request cycle must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestCycle) -> list[str]: ...


@dataclass
class AccessRequestCycleRequiredCodeRule:
    message: str

    def check(self, item: AccessRequestCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestCycleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AccessRequestCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class AccessRequestCycleCodePrefixRule:
    prefix: str

    def check(self, item: AccessRequestCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AccessRequestCycleRequiredJobIdRule:
    message: str

    def check(self, item: AccessRequestCycle) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestCycleTitleLengthRule:
    max_length: int

    def check(self, item: AccessRequestCycle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestCycleValidator:
    """Runs every rule of a access request cycle."""

    rules: list[AccessRequestCycleRule]

    def validate(self, item: AccessRequestCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AccessRequestCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_cycle_validator() -> AccessRequestCycleValidator:
    return AccessRequestCycleValidator(
        rules=[AccessRequestCycleRequiredCodeRule(message="access request cycle needs this field"), AccessRequestCycleAllowedCodeRule(allowed=[]), AccessRequestCycleCodePrefixRule(prefix="ACM"), AccessRequestCycleRequiredJobIdRule(message="access request cycle needs an entry"), AccessRequestCycleTitleLengthRule(max_length=120)],
    )


@dataclass
class AccessRequestCycleView:
    """How screens and exports show a access request cycle."""

    code_text: str
    title: str
    job_id_text: str
    ratio: str
    score_text: str
    amount: str
    status_label: str


def to_access_request_cycle_view(item: AccessRequestCycle) -> AccessRequestCycleView:
    return AccessRequestCycleView(
        code_text=truncate(item.code, 40),
        title=item.title,
        job_id_text=item.job_id,
        ratio=format(item.ratio, ".2f"),
        score_text=format(item.score, ".2f"),
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_access_request_cycle_views(items: list[AccessRequestCycle]) -> list[AccessRequestCycleView]:
    views: list[AccessRequestCycleView] = []
    for item in items:
        views.append(to_access_request_cycle_view(item))
    return views


def sum_access_request_cycle_view(view: AccessRequestCycleView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_score = float(view.score_text)
    parsed_amount = float(view.amount)
    return parsed_ratio + parsed_score + parsed_amount


def normalize_access_request_cycle_code(code: str) -> str:
    """Puts a access request cycle code in its canonical ARC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ARC-"):
        return clean
    return f"ARC-{clean.replace(' ', '-')}"


def merge_access_request_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_access_request_cycle(score: float) -> str:
    """Names the band a access request cycle score falls in."""
    if score < 39.3:
        return "high"
    if score < 50.3:
        return "critical"
    if score < 84.7:
        return "elevated"
    return "ok"


def summarize_audit_templates_for_cycle(items: list[AuditTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_access_request_cycles_from_template(items: list[AuditTemplate]) -> list[AccessRequestCycle]:
    out: list[AccessRequestCycle] = []
    for item in items:
        derived = new_access_request_cycle(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def classify_access_request_cycle_extra(item: AccessRequestCycle) -> str:
    return normalize_pending_audit_entry_code(item.code)
