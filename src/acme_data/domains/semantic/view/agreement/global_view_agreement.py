"""Global view agreements: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalViewAgreementStatus(StrEnum):
    """Where a global view agreement is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalViewAgreement:
    """One global view agreement, with what the planners need to act on it."""

    code: str
    title: str
    phone: str
    owner_id: str
    currency: str
    ceiling: float
    status: GlobalViewAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalViewAgreementStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalViewAgreementStatus) -> bool:
        match self.status:
            case GlobalViewAgreementStatus.PLANNED:
                return next_ == GlobalViewAgreementStatus.CANCELLED
            case GlobalViewAgreementStatus.SCHEDULED:
                match next_:
                    case GlobalViewAgreementStatus.IN_PROGRESS | GlobalViewAgreementStatus.COMPLETED:
                        return True
                return False
            case GlobalViewAgreementStatus.IN_PROGRESS:
                return next_ == GlobalViewAgreementStatus.COMPLETED
            case GlobalViewAgreementStatus.COMPLETED:
                return next_ == GlobalViewAgreementStatus.CANCELLED
        return False

    def move_to(self, next_: GlobalViewAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global view agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.ceiling

    def copy(self) -> GlobalViewAgreement:
        return GlobalViewAgreement(
            code=self.code,
            title=self.title,
            phone=self.phone,
            owner_id=self.owner_id,
            currency=self.currency,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_view_agreement(code: str, title: str) -> GlobalViewAgreement:
    """Starts a global view agreement in status planned."""
    return GlobalViewAgreement(
        code=code,
        title=title,
        phone="",
        owner_id="",
        currency="",
        ceiling=0.0,
        status=GlobalViewAgreementStatus.PLANNED,
    )


class GlobalViewAgreementRule(Protocol):
    """A rule a global view agreement must pass. Check returns its problems, or none."""

    def check(self, item: GlobalViewAgreement) -> list[str]: ...


@dataclass
class GlobalViewAgreementPhoneLengthRule:
    max_length: int

    def check(self, item: GlobalViewAgreement) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalViewAgreementOwnerIdLengthRule:
    max_length: int

    def check(self, item: GlobalViewAgreement) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalViewAgreementRequiredOwnerIdRule:
    message: str

    def check(self, item: GlobalViewAgreement) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalViewAgreementValidator:
    """Runs every rule of a global view agreement."""

    rules: list[GlobalViewAgreementRule]

    def validate(self, item: GlobalViewAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalViewAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalViewAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_view_agreement_validator() -> GlobalViewAgreementValidator:
    return GlobalViewAgreementValidator(
        rules=[GlobalViewAgreementPhoneLengthRule(max_length=80), GlobalViewAgreementOwnerIdLengthRule(max_length=64), GlobalViewAgreementRequiredOwnerIdRule(message="global view agreement needs an entry")],
    )


class GlobalViewAgreementFactor(Protocol):
    """One step of the global view agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalViewAgreement, value: float) -> float: ...


@dataclass
class GlobalViewAgreementCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: GlobalViewAgreement, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class TitleGlobalViewAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: GlobalViewAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredGlobalViewAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalViewAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentGlobalViewAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalViewAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGlobalViewAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalViewAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlobalViewAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalViewAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalViewAgreementEngine:
    """Runs the global view agreement steps in order and keeps a trace of each."""

    steps: list[GlobalViewAgreementFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalViewAgreement) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalViewAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_view_agreement_engine(flags: Registry) -> GlobalViewAgreementEngine:
    return GlobalViewAgreementEngine(
        steps=[GlobalViewAgreementCeilingOffsetAdjuster(weight=0.11), TitleGlobalViewAgreementAdjuster(factors={"online": 1.36, "north": 0.91, "retail": 0.84}), TieredGlobalViewAgreementAdjuster(bounds=[3504.0, 5196.0, 5602.0, 6553.0], rates=[1.01, 0.83, 1.12, 1.05]), PercentGlobalViewAgreementAdjuster(percent=-13.8), CapGlobalViewAgreementAdjuster(cap=12628.0), FlaggedGlobalViewAgreementAdjuster(flags=flags, flag="global-view-agreement-global", percent=-0.8)],
        trace=[],
        floor=4.9,
        ceiling=46825.4,
    )


@dataclass
class GlobalViewAgreementView:
    """How screens and exports show a global view agreement."""

    code: str
    title: str
    phone: str
    owner_id: str
    currency_text: str
    ceiling_text: str
    status_label: str


def to_global_view_agreement_view(item: GlobalViewAgreement) -> GlobalViewAgreementView:
    return GlobalViewAgreementView(
        code=item.code,
        title=item.title,
        phone=truncate(item.phone, 64),
        owner_id=item.owner_id,
        currency_text=truncate(item.currency, 40),
        ceiling_text=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_view_agreement_views(items: list[GlobalViewAgreement]) -> list[GlobalViewAgreementView]:
    views: list[GlobalViewAgreementView] = []
    for item in items:
        views.append(to_global_view_agreement_view(item))
    return views


def sum_global_view_agreement_view(view: GlobalViewAgreementView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    return parsed_ceiling


def probe_global_view_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-view-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_global_view_agreement_code(code: str) -> str:
    """Puts a global view agreement code in its canonical GVA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GVA-"):
        return clean
    return f"GVA-{clean.replace(' ', '-')}"


def global_view_agreement_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_global_view_agreement(score: float) -> str:
    """Names the band a global view agreement score falls in."""
    if score < 27.7:
        return "minimal"
    if score < 48.3:
        return "elevated"
    if score < 97.7:
        return "ok"
    return "critical"
