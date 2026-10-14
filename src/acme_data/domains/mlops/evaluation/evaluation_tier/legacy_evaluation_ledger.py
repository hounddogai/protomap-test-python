"""Legacy evaluation ledgers: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyEvaluationLedgerStatus(StrEnum):
    """Where a legacy evaluation ledger is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyEvaluationLedger:
    """One legacy evaluation ledger, with what the planners need to act on it."""

    code: str
    label: str
    revision: int
    source: str
    feature_name: str
    checksum: str
    floor_value: float
    weight: float
    locale: str
    status: LegacyEvaluationLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyEvaluationLedgerStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyEvaluationLedgerStatus) -> bool:
        match self.status:
            case LegacyEvaluationLedgerStatus.IDLE:
                match next_:
                    case LegacyEvaluationLedgerStatus.STOPPED:
                        return True
                return False
            case LegacyEvaluationLedgerStatus.WARMING:
                return next_ == LegacyEvaluationLedgerStatus.READY or next_ == LegacyEvaluationLedgerStatus.DRAINING
            case LegacyEvaluationLedgerStatus.READY:
                return next_ == LegacyEvaluationLedgerStatus.DRAINING or next_ == LegacyEvaluationLedgerStatus.STOPPED
            case LegacyEvaluationLedgerStatus.DRAINING:
                match next_:
                    case LegacyEvaluationLedgerStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyEvaluationLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy evaluation ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'legacy evaluation ledger'} {self.code}"

    def net_load(self) -> float:
        return round(self.floor_value + self.weight, 2)

    def copy(self) -> LegacyEvaluationLedger:
        return LegacyEvaluationLedger(
            code=self.code,
            label=self.label,
            revision=self.revision,
            source=self.source,
            feature_name=self.feature_name,
            checksum=self.checksum,
            floor_value=self.floor_value,
            weight=self.weight,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_legacy_evaluation_ledger(code: str, label: str) -> LegacyEvaluationLedger:
    """Starts a legacy evaluation ledger in status idle."""
    return LegacyEvaluationLedger(
        code=code,
        label=label,
        revision=0,
        source="",
        feature_name="",
        checksum="",
        floor_value=0.0,
        weight=0.0,
        locale="",
        status=LegacyEvaluationLedgerStatus.IDLE,
    )


class LegacyEvaluationLedgerRule(Protocol):
    """A rule a legacy evaluation ledger must pass. Check returns its problems, or none."""

    def check(self, item: LegacyEvaluationLedger) -> list[str]: ...


@dataclass
class LegacyEvaluationLedgerWeightRangeRule:
    min: float
    max: float

    def check(self, item: LegacyEvaluationLedger) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyEvaluationLedgerRequiredLabelRule:
    message: str

    def check(self, item: LegacyEvaluationLedger) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyEvaluationLedgerRequiredFeatureNameRule:
    message: str

    def check(self, item: LegacyEvaluationLedger) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyEvaluationLedgerValidator:
    """Runs every rule of a legacy evaluation ledger."""

    rules: list[LegacyEvaluationLedgerRule]

    def validate(self, item: LegacyEvaluationLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyEvaluationLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyEvaluationLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_evaluation_ledger_validator() -> LegacyEvaluationLedgerValidator:
    return LegacyEvaluationLedgerValidator(
        rules=[LegacyEvaluationLedgerWeightRangeRule(min=7.1, max=3995.2), LegacyEvaluationLedgerRequiredLabelRule(message="legacy evaluation ledger needs a value"), LegacyEvaluationLedgerRequiredFeatureNameRule(message="legacy evaluation ledger needs a value")],
    )


@dataclass
class LegacyEvaluationLedgerView:
    """How screens and exports show a legacy evaluation ledger."""

    code: str
    label: str
    revision: str
    source_text: str
    feature_name: str
    checksum: str
    floor_value: str
    weight_text: str
    locale: str
    status_label: str


def to_legacy_evaluation_ledger_view(item: LegacyEvaluationLedger) -> LegacyEvaluationLedgerView:
    return LegacyEvaluationLedgerView(
        code=item.code,
        label=item.label,
        revision=str(item.revision),
        source_text=item.source,
        feature_name=item.feature_name,
        checksum=item.checksum,
        floor_value=format(item.floor_value, ".2f"),
        weight_text=format(item.weight, ".2f"),
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_evaluation_ledger_views(items: list[LegacyEvaluationLedger]) -> list[LegacyEvaluationLedgerView]:
    views: list[LegacyEvaluationLedgerView] = []
    for item in items:
        views.append(to_legacy_evaluation_ledger_view(item))
    return views


def sum_legacy_evaluation_ledger_view(view: LegacyEvaluationLedgerView) -> float:
    parsed_revision = int(view.revision)
    parsed_floor_value = float(view.floor_value)
    parsed_weight = float(view.weight_text)
    return float(parsed_revision) + parsed_floor_value + parsed_weight


def classify_legacy_evaluation_ledger(score: float) -> str:
    """Names the band a legacy evaluation ledger score falls in."""
    if score < 8.2:
        return "critical"
    if score < 13.6:
        return "ok"
    if score < 27.7:
        return "watch"
    if score < 50.6:
        return "minimal"
    return "high"


def probe_legacy_evaluation_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-evaluation-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
