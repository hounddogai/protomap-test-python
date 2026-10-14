"""Manual consent requests: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualConsentRequestStatus(StrEnum):
    """Where a manual consent request is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualConsentRequest:
    """One manual consent request, with what the planners need to act on it."""

    code: str
    name: str
    sample_rate: float
    attempts: int
    window_days: int
    schema_version: int
    model_id: str
    status: ManualConsentRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualConsentRequestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualConsentRequestStatus) -> bool:
        match self.status:
            case ManualConsentRequestStatus.DRAFT:
                return next_ == ManualConsentRequestStatus.PENDING or next_ == ManualConsentRequestStatus.SUSPENDED
            case ManualConsentRequestStatus.PENDING:
                return next_ == ManualConsentRequestStatus.ACTIVE
            case ManualConsentRequestStatus.ACTIVE:
                match next_:
                    case ManualConsentRequestStatus.SUSPENDED | ManualConsentRequestStatus.CLOSED:
                        return True
                return False
            case ManualConsentRequestStatus.SUSPENDED:
                return next_ == ManualConsentRequestStatus.CLOSED
        return False

    def move_to(self, next_: ManualConsentRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual consent request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'manual consent request'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.window_days) - float(self.attempts), 2)

    def copy(self) -> ManualConsentRequest:
        return ManualConsentRequest(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            attempts=self.attempts,
            window_days=self.window_days,
            schema_version=self.schema_version,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_consent_request(code: str, name: str) -> ManualConsentRequest:
    """Starts a manual consent request in status draft."""
    return ManualConsentRequest(
        code=code,
        name=name,
        sample_rate=0.0,
        attempts=0,
        window_days=0,
        schema_version=0,
        model_id="",
        status=ManualConsentRequestStatus.DRAFT,
    )


class ManualConsentRequestRule(Protocol):
    """A rule a manual consent request must pass. Check returns its problems, or none."""

    def check(self, item: ManualConsentRequest) -> list[str]: ...


@dataclass
class ManualConsentRequestCodePrefixRule:
    prefix: str

    def check(self, item: ManualConsentRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualConsentRequestRequiredModelIdRule:
    message: str

    def check(self, item: ManualConsentRequest) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualConsentRequestSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: ManualConsentRequest) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class ManualConsentRequestRequiredCodeRule:
    message: str

    def check(self, item: ManualConsentRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualConsentRequestSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ManualConsentRequest) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class ManualConsentRequestCodeLengthRule:
    max_length: int

    def check(self, item: ManualConsentRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualConsentRequestValidator:
    """Runs every rule of a manual consent request."""

    rules: list[ManualConsentRequestRule]

    def validate(self, item: ManualConsentRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualConsentRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualConsentRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_consent_request_validator() -> ManualConsentRequestValidator:
    return ManualConsentRequestValidator(
        rules=[ManualConsentRequestCodePrefixRule(prefix="OPS"), ManualConsentRequestRequiredModelIdRule(message="manual consent request needs a value"), ManualConsentRequestSchemaVersionRangeRule(min=32, max=255), ManualConsentRequestRequiredCodeRule(message="manual consent request needs a value"), ManualConsentRequestSampleRateRangeRule(min=1.4, max=573.5), ManualConsentRequestCodeLengthRule(max_length=3600)],
    )


class ManualConsentRequestModifier(Protocol):
    """One step of the manual consent request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualConsentRequest, value: float) -> float: ...


@dataclass
class ManualConsentRequestAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: ManualConsentRequest, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class NameManualConsentRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ManualConsentRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingManualConsentRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualConsentRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualConsentRequestEngine:
    """Runs the manual consent request steps in order and keeps a trace of each."""

    steps: list[ManualConsentRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualConsentRequest) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[ManualConsentRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_consent_request_engine() -> ManualConsentRequestEngine:
    return ManualConsentRequestEngine(
        steps=[ManualConsentRequestAttemptsOffsetAdjuster(weight=1.61), NameManualConsentRequestAdjuster(factors={"north": 0.97, "online": 1.24, "west": 1.02}), RoundingManualConsentRequestAdjuster(step=5.0)],
        trace=[],
        floor=2.0,
        ceiling=19298.1,
    )


@dataclass
class ManualConsentRequestView:
    """How screens and exports show a manual consent request."""

    code: str
    name: str
    sample_rate: str
    attempts: str
    window_days_text: str
    schema_version_text: str
    model_id: str
    status_label: str


def to_manual_consent_request_view(item: ManualConsentRequest) -> ManualConsentRequestView:
    return ManualConsentRequestView(
        code=truncate(item.code, 120),
        name=item.name,
        sample_rate=format(item.sample_rate, ".2f"),
        attempts=str(item.attempts),
        window_days_text=str(item.window_days),
        schema_version_text=str(item.schema_version),
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_manual_consent_request_views(items: list[ManualConsentRequest]) -> list[ManualConsentRequestView]:
    views: list[ManualConsentRequestView] = []
    for item in items:
        views.append(to_manual_consent_request_view(item))
    return views


def sum_manual_consent_request_view(view: ManualConsentRequestView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_attempts = int(view.attempts)
    parsed_window_days = int(view.window_days_text)
    return parsed_sample_rate + float(parsed_attempts) + float(parsed_window_days)


@dataclass
class ManualConsentRequestReport:
    """Totals of manual consent requests by name."""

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


def build_manual_consent_request_report(
    title: str,
    items: list[ManualConsentRequest],
    clock: Clock,
) -> ManualConsentRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return ManualConsentRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_consent_request_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def manual_consent_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_manual_consent_request_code(code: str) -> str:
    """Puts a manual consent request code in its canonical MCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MCR-"):
        return clean
    return f"MCR-{clean.replace(' ', '-')}"
