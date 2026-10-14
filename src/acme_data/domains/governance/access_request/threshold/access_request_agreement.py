"""Access request agreements: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.consent_group.adaptive_consent_preference import AdaptiveConsentPreference
from acme_data.domains.governance.consent.consent_group.consent_proposal import normalize_consent_proposal_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AccessRequestAgreementStatus(StrEnum):
    """Where a access request agreement is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AccessRequestAgreement:
    """A access request agreement. Its code is unique within a tenant."""

    code: str
    name: str
    reviewer: str
    revision: int
    cost: float
    drift: float
    version: int
    model_id: str
    archived: bool
    description: str
    priority: int
    status: AccessRequestAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestAgreementStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestAgreementStatus) -> bool:
        match self.status:
            case AccessRequestAgreementStatus.CREATED:
                match next_:
                    case AccessRequestAgreementStatus.PUBLISHED:
                        return True
                return False
            case AccessRequestAgreementStatus.VALIDATED:
                match next_:
                    case AccessRequestAgreementStatus.RETIRED:
                        return True
                return False
            case AccessRequestAgreementStatus.PUBLISHED:
                match next_:
                    case AccessRequestAgreementStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AccessRequestAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_value(self) -> float:
        return round(self.drift * float(self.priority), 2)

    def copy(self) -> AccessRequestAgreement:
        return AccessRequestAgreement(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            revision=self.revision,
            cost=self.cost,
            drift=self.drift,
            version=self.version,
            model_id=self.model_id,
            archived=self.archived,
            description=self.description,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_access_request_agreement(code: str, name: str) -> AccessRequestAgreement:
    """Starts a access request agreement in status created."""
    return AccessRequestAgreement(
        code=code,
        name=name,
        reviewer="",
        revision=0,
        cost=0.0,
        drift=0.0,
        version=0,
        model_id="",
        archived=False,
        description="",
        priority=0,
        status=AccessRequestAgreementStatus.CREATED,
    )


class AccessRequestAgreementRule(Protocol):
    """A rule a access request agreement must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestAgreement) -> list[str]: ...


@dataclass
class AccessRequestAgreementCodePrefixRule:
    prefix: str

    def check(self, item: AccessRequestAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AccessRequestAgreementRequiredReviewerRule:
    message: str

    def check(self, item: AccessRequestAgreement) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestAgreementArchivedGuardRule:
    limit: int

    def check(self, item: AccessRequestAgreement) -> list[str]:
        if item.archived and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while archived"]
        return []


@dataclass
class AccessRequestAgreementCostRangeRule:
    min: float
    max: float

    def check(self, item: AccessRequestAgreement) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AccessRequestAgreementValidator:
    """Runs every rule of a access request agreement."""

    rules: list[AccessRequestAgreementRule]

    def validate(self, item: AccessRequestAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AccessRequestAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_agreement_validator() -> AccessRequestAgreementValidator:
    return AccessRequestAgreementValidator(
        rules=[AccessRequestAgreementCodePrefixRule(prefix="Q"), AccessRequestAgreementRequiredReviewerRule(message="access request agreement needs a value"), AccessRequestAgreementArchivedGuardRule(limit=255), AccessRequestAgreementCostRangeRule(min=8.6, max=4168.3)],
    )


class AccessRequestAgreementAdjuster(Protocol):
    """One step of the access request agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestAgreement, value: float) -> float: ...


@dataclass
class FlaggedAccessRequestAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AccessRequestAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAccessRequestAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AccessRequestAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapAccessRequestAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AccessRequestAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingAccessRequestAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AccessRequestAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AccessRequestAgreementEngine:
    """Runs the access request agreement steps in order and keeps a trace of each."""

    steps: list[AccessRequestAgreementAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AccessRequestAgreement) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[AccessRequestAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_access_request_agreement_engine(flags: Registry) -> AccessRequestAgreementEngine:
    return AccessRequestAgreementEngine(
        steps=[FlaggedAccessRequestAgreementAdjuster(flags=flags, flag="access-request-agreement-tiered", percent=-9.0), MinimumAccessRequestAgreementAdjuster(minimum=32.3), CapAccessRequestAgreementAdjuster(cap=9102.0), RoundingAccessRequestAgreementAdjuster(step=0.05)],
        trace=[],
        floor=1.5,
        ceiling=19140.5,
    )


@dataclass
class AccessRequestAgreementReport:
    """Totals of access request agreements by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_access_request_agreement_report(
    title: str,
    items: list[AccessRequestAgreement],
    clock: Clock,
) -> AccessRequestAgreementReport:
    groups: dict[str, list[AccessRequestAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AccessRequestAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return AccessRequestAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def access_request_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21826.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21826.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_access_request_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("access-request-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def access_request_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_access_request_agreement_code(code: str) -> str:
    """Puts a access request agreement code in its canonical ARA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ARA-"):
        return clean
    return f"ARA-{clean.replace(' ', '-')}"


def summarize_adaptive_consent_preferences_for_agreement(
    items: list[AdaptiveConsentPreference],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_access_request_agreements_from_preference(
    items: list[AdaptiveConsentPreference],
) -> list[AccessRequestAgreement]:
    out: list[AccessRequestAgreement] = []
    for item in items:
        derived = new_access_request_agreement(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def apply_access_request_agreement(item: AccessRequestAgreement) -> str:
    return normalize_consent_proposal_code(item.code)
