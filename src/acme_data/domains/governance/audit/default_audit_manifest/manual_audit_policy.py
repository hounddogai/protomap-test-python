"""Manual audit policies: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.audit_batch.batched_audit_batch import BatchedAuditBatch
from acme_data.domains.governance.audit.audit_batch.scheduled_audit_claim import scheduled_audit_claim_bucket
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualAuditPolicyStatus(StrEnum):
    """Where a manual audit policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualAuditPolicy:
    """A manual audit policy. Its code is unique within a tenant."""

    code: str
    name: str
    currency: str
    owner_team: str
    timezone: str
    sequence: int
    locale: str
    country: str
    status: ManualAuditPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualAuditPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualAuditPolicyStatus) -> bool:
        match self.status:
            case ManualAuditPolicyStatus.DRAFT:
                match next_:
                    case ManualAuditPolicyStatus.ACTIVE | ManualAuditPolicyStatus.CLOSED:
                        return True
                return False
            case ManualAuditPolicyStatus.PENDING:
                return next_ == ManualAuditPolicyStatus.CLOSED
            case ManualAuditPolicyStatus.ACTIVE:
                match next_:
                    case ManualAuditPolicyStatus.CLOSED:
                        return True
                return False
            case ManualAuditPolicyStatus.SUSPENDED:
                match next_:
                    case ManualAuditPolicyStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualAuditPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual audit policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual audit policy'} {self.code}"

    def measured_value(self) -> float:
        return float(self.sequence)

    def copy(self) -> ManualAuditPolicy:
        return ManualAuditPolicy(
            code=self.code,
            name=self.name,
            currency=self.currency,
            owner_team=self.owner_team,
            timezone=self.timezone,
            sequence=self.sequence,
            locale=self.locale,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_manual_audit_policy(code: str, name: str) -> ManualAuditPolicy:
    """Starts a manual audit policy in status draft."""
    return ManualAuditPolicy(
        code=code,
        name=name,
        currency="",
        owner_team="",
        timezone="",
        sequence=0,
        locale="",
        country="",
        status=ManualAuditPolicyStatus.DRAFT,
    )


class ManualAuditPolicyRule(Protocol):
    """A rule a manual audit policy must pass. Check returns its problems, or none."""

    def check(self, item: ManualAuditPolicy) -> list[str]: ...


@dataclass
class ManualAuditPolicyRequiredCodeRule:
    message: str

    def check(self, item: ManualAuditPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualAuditPolicyCurrencyLengthRule:
    max_length: int

    def check(self, item: ManualAuditPolicy) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualAuditPolicyCodeLengthRule:
    max_length: int

    def check(self, item: ManualAuditPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualAuditPolicyValidator:
    """Runs every rule of a manual audit policy."""

    rules: list[ManualAuditPolicyRule]

    def validate(self, item: ManualAuditPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualAuditPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualAuditPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_audit_policy_validator() -> ManualAuditPolicyValidator:
    return ManualAuditPolicyValidator(
        rules=[ManualAuditPolicyRequiredCodeRule(message="manual audit policy needs an entry"), ManualAuditPolicyCurrencyLengthRule(max_length=80), ManualAuditPolicyCodeLengthRule(max_length=64)],
    )


class ManualAuditPolicyModifier(Protocol):
    """One step of the manual audit policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualAuditPolicy, value: float) -> float: ...


@dataclass
class CapManualAuditPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualAuditPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingManualAuditPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualAuditPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumManualAuditPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualAuditPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentManualAuditPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualAuditPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualAuditPolicyEngine:
    """Runs the manual audit policy steps in order and keeps a trace of each."""

    steps: list[ManualAuditPolicyModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualAuditPolicy) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ManualAuditPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_audit_policy_engine() -> ManualAuditPolicyEngine:
    return ManualAuditPolicyEngine(
        steps=[CapManualAuditPolicyAdjuster(cap=40556.0), RoundingManualAuditPolicyAdjuster(step=0.1), MinimumManualAuditPolicyAdjuster(minimum=42.4), PercentManualAuditPolicyAdjuster(percent=22.0)],
        trace=[],
        floor=1.0,
        ceiling=84599.8,
    )


@dataclass
class ManualAuditPolicyView:
    """How screens and exports show a manual audit policy."""

    code: str
    name: str
    currency: str
    owner_team: str
    timezone: str
    sequence: str
    locale: str
    country: str
    status_label: str


def to_manual_audit_policy_view(item: ManualAuditPolicy) -> ManualAuditPolicyView:
    return ManualAuditPolicyView(
        code=item.code,
        name=item.name,
        currency=item.currency,
        owner_team=item.owner_team,
        timezone=item.timezone,
        sequence=str(item.sequence),
        locale=item.locale,
        country=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_manual_audit_policy_views(items: list[ManualAuditPolicy]) -> list[ManualAuditPolicyView]:
    views: list[ManualAuditPolicyView] = []
    for item in items:
        views.append(to_manual_audit_policy_view(item))
    return views


def sum_manual_audit_policy_view(view: ManualAuditPolicyView) -> float:
    parsed_sequence = int(view.sequence)
    return float(parsed_sequence)


def normalize_manual_audit_policy_code(code: str) -> str:
    """Puts a manual audit policy code in its canonical MAP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MAP-"):
        return clean
    return f"MAP-{clean.replace(' ', '-')}"


def manual_audit_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78526.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78526.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_manual_audit_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-audit-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_manual_audit_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_batched_audit_batches_for_policy(items: list[BatchedAuditBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_manual_audit_policies_from_batch(items: list[BatchedAuditBatch]) -> list[ManualAuditPolicy]:
    out: list[ManualAuditPolicy] = []
    for item in items:
        derived = new_manual_audit_policy(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def resolve_manual_audit_policy(item: ManualAuditPolicy) -> str:
    return scheduled_audit_claim_bucket(item.measured_value())
