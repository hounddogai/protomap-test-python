"""Default consent claims: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultConsentClaimStatus(StrEnum):
    """Where a default consent claim is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultConsentClaim:
    """The record of a default consent claim and its current status."""

    code: str
    name: str
    starts_at: int
    null_ratio: float
    description: str
    margin: float
    attempts: int
    batch_size: int
    model_id: str
    status: DefaultConsentClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultConsentClaimStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultConsentClaimStatus) -> bool:
        match self.status:
            case DefaultConsentClaimStatus.PROPOSED:
                return next_ == DefaultConsentClaimStatus.REJECTED or next_ == DefaultConsentClaimStatus.WITHDRAWN
            case DefaultConsentClaimStatus.APPROVED:
                match next_:
                    case DefaultConsentClaimStatus.WITHDRAWN:
                        return True
                return False
            case DefaultConsentClaimStatus.REJECTED:
                match next_:
                    case DefaultConsentClaimStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultConsentClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default consent claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_value(self) -> float:
        return round(self.null_ratio + float(self.starts_at), 2)

    def copy(self) -> DefaultConsentClaim:
        return DefaultConsentClaim(
            code=self.code,
            name=self.name,
            starts_at=self.starts_at,
            null_ratio=self.null_ratio,
            description=self.description,
            margin=self.margin,
            attempts=self.attempts,
            batch_size=self.batch_size,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_consent_claim(code: str, name: str) -> DefaultConsentClaim:
    """Starts a default consent claim in status proposed."""
    return DefaultConsentClaim(
        code=code,
        name=name,
        starts_at=0,
        null_ratio=0.0,
        description="",
        margin=0.0,
        attempts=0,
        batch_size=0,
        model_id="",
        status=DefaultConsentClaimStatus.PROPOSED,
    )


class DefaultConsentClaimRule(Protocol):
    """A rule a default consent claim must pass. Check returns its problems, or none."""

    def check(self, item: DefaultConsentClaim) -> list[str]: ...


@dataclass
class DefaultConsentClaimRequiredCodeRule:
    message: str

    def check(self, item: DefaultConsentClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultConsentClaimDescriptionLengthRule:
    max_length: int

    def check(self, item: DefaultConsentClaim) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultConsentClaimCodeLengthRule:
    max_length: int

    def check(self, item: DefaultConsentClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultConsentClaimRequiredNameRule:
    message: str

    def check(self, item: DefaultConsentClaim) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultConsentClaimCodePrefixRule:
    prefix: str

    def check(self, item: DefaultConsentClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultConsentClaimValidator:
    """Runs every rule of a default consent claim."""

    rules: list[DefaultConsentClaimRule]

    def validate(self, item: DefaultConsentClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultConsentClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultConsentClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_consent_claim_validator() -> DefaultConsentClaimValidator:
    return DefaultConsentClaimValidator(
        rules=[DefaultConsentClaimRequiredCodeRule(message="default consent claim needs this field"), DefaultConsentClaimDescriptionLengthRule(max_length=1000), DefaultConsentClaimCodeLengthRule(max_length=32), DefaultConsentClaimRequiredNameRule(message="default consent claim needs this field"), DefaultConsentClaimCodePrefixRule(prefix="REF")],
    )


class DefaultConsentClaimAdjuster(Protocol):
    """One step of the default consent claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultConsentClaim, value: float) -> float: ...


@dataclass
class FlaggedDefaultConsentClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultConsentClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDefaultConsentClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultConsentClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDefaultConsentClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultConsentClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameDefaultConsentClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DefaultConsentClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentDefaultConsentClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultConsentClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultConsentClaimEngine:
    """Runs the default consent claim steps in order and keeps a trace of each."""

    steps: list[DefaultConsentClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultConsentClaim) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultConsentClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_consent_claim_engine(flags: Registry) -> DefaultConsentClaimEngine:
    return DefaultConsentClaimEngine(
        steps=[FlaggedDefaultConsentClaimAdjuster(flags=flags, flag="default-consent-claim-regional", percent=-0.2), CapDefaultConsentClaimAdjuster(cap=17819.0), RoundingDefaultConsentClaimAdjuster(step=0.05), NameDefaultConsentClaimAdjuster(factors={"west": 1.38}), PercentDefaultConsentClaimAdjuster(percent=-24.0)],
        trace=[],
        floor=2.5,
        ceiling=99820.0,
    )


@dataclass
class DefaultConsentClaimView:
    """How screens and exports show a default consent claim."""

    code_text: str
    name_text: str
    starts_at_text: str
    null_ratio_text: str
    description_text: str
    margin_text: str
    attempts: str
    batch_size: str
    model_id_text: str
    status_label: str


def to_default_consent_claim_view(item: DefaultConsentClaim) -> DefaultConsentClaimView:
    return DefaultConsentClaimView(
        code_text=item.code,
        name_text=item.name,
        starts_at_text=str(item.starts_at),
        null_ratio_text=format(item.null_ratio, ".2f"),
        description_text=item.description,
        margin_text=format(item.margin, ".2f"),
        attempts=str(item.attempts),
        batch_size=str(item.batch_size),
        model_id_text=truncate(item.model_id, 40),
        status_label=f"{item.status}".upper(),
    )


def to_default_consent_claim_views(items: list[DefaultConsentClaim]) -> list[DefaultConsentClaimView]:
    views: list[DefaultConsentClaimView] = []
    for item in items:
        views.append(to_default_consent_claim_view(item))
    return views


def sum_default_consent_claim_view(view: DefaultConsentClaimView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_margin = float(view.margin_text)
    return float(parsed_starts_at) + parsed_null_ratio + parsed_margin


@dataclass
class DefaultConsentClaimReport:
    """Totals of default consent claims by name."""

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


def build_default_consent_claim_report(
    title: str,
    items: list[DefaultConsentClaim],
    clock: Clock,
) -> DefaultConsentClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return DefaultConsentClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_default_consent_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-consent-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def default_consent_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22532.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22532.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_default_consent_claim_code(code: str) -> str:
    """Puts a default consent claim code in its canonical DCC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DCC-"):
        return clean
    return f"DCC-{clean.replace(' ', '-')}"
