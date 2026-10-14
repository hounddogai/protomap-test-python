"""Tag policy ledgers: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class TagPolicyLedgerStatus(StrEnum):
    """Where a tag policy ledger is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TagPolicyLedger:
    """One tag policy ledger, with what the planners need to act on it."""

    code: str
    name: str
    active: bool
    tags: list[str]
    freshness_hours: int
    external_ref: str
    weight: float
    bytes_scanned: int
    status: TagPolicyLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyLedgerStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyLedgerStatus) -> bool:
        match self.status:
            case TagPolicyLedgerStatus.PLANNED:
                match next_:
                    case TagPolicyLedgerStatus.SCHEDULED | TagPolicyLedgerStatus.COMPLETED:
                        return True
                return False
            case TagPolicyLedgerStatus.SCHEDULED:
                match next_:
                    case TagPolicyLedgerStatus.IN_PROGRESS | TagPolicyLedgerStatus.CANCELLED:
                        return True
                return False
            case TagPolicyLedgerStatus.IN_PROGRESS:
                return next_ == TagPolicyLedgerStatus.COMPLETED or next_ == TagPolicyLedgerStatus.CANCELLED
            case TagPolicyLedgerStatus.COMPLETED:
                match next_:
                    case TagPolicyLedgerStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicyLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_total(self) -> float:
        return round(float(self.freshness_hours) * self.weight, 2)

    def copy(self) -> TagPolicyLedger:
        return TagPolicyLedger(
            code=self.code,
            name=self.name,
            active=self.active,
            tags=self.tags,
            freshness_hours=self.freshness_hours,
            external_ref=self.external_ref,
            weight=self.weight,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tag_policy_ledger(code: str, name: str) -> TagPolicyLedger:
    """Starts a tag policy ledger in status planned."""
    return TagPolicyLedger(
        code=code,
        name=name,
        active=False,
        tags=[],
        freshness_hours=0,
        external_ref="",
        weight=0.0,
        bytes_scanned=0,
        status=TagPolicyLedgerStatus.PLANNED,
    )


class TagPolicyLedgerRule(Protocol):
    """A rule a tag policy ledger must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyLedger) -> list[str]: ...


@dataclass
class TagPolicyLedgerAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TagPolicyLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class TagPolicyLedgerRequiredExternalRefRule:
    message: str

    def check(self, item: TagPolicyLedger) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyLedgerTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: TagPolicyLedger) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class TagPolicyLedgerValidator:
    """Runs every rule of a tag policy ledger."""

    rules: list[TagPolicyLedgerRule]

    def validate(self, item: TagPolicyLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TagPolicyLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_ledger_validator() -> TagPolicyLedgerValidator:
    return TagPolicyLedgerValidator(
        rules=[TagPolicyLedgerAllowedCodeRule(allowed=["primary", "legacy"]), TagPolicyLedgerRequiredExternalRefRule(message="tag policy ledger needs this field"), TagPolicyLedgerTagsLimitRule(max_count=80, banned=["pending"])],
    )


class TagPolicyLedgerModifier(Protocol):
    """One step of the tag policy ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicyLedger, value: float) -> float: ...


@dataclass
class TieredTagPolicyLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TagPolicyLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapTagPolicyLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TagPolicyLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameTagPolicyLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: TagPolicyLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentTagPolicyLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TagPolicyLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TagPolicyLedgerWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: TagPolicyLedger, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class MinimumTagPolicyLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TagPolicyLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TagPolicyLedgerEngine:
    """Runs the tag policy ledger steps in order and keeps a trace of each."""

    steps: list[TagPolicyLedgerModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TagPolicyLedger) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[TagPolicyLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tag_policy_ledger_engine() -> TagPolicyLedgerEngine:
    return TagPolicyLedgerEngine(
        steps=[TieredTagPolicyLedgerAdjuster(bounds=[4687.0, 4853.0, 5639.0, 9754.0], rates=[0.99, 1.12, 1.15, 1.13]), CapTagPolicyLedgerAdjuster(cap=45073.0), NameTagPolicyLedgerAdjuster(factors={"south": 0.72, "west": 1.09}), PercentTagPolicyLedgerAdjuster(percent=-23.8), TagPolicyLedgerWeightOffsetAdjuster(weight=1.88), MinimumTagPolicyLedgerAdjuster(minimum=19.6)],
        trace=[],
        floor=4.1,
        ceiling=53552.5,
    )


@dataclass
class TagPolicyLedgerView:
    """How screens and exports show a tag policy ledger."""

    code: str
    name: str
    active: str
    freshness_hours: str
    external_ref: str
    weight: str
    bytes_scanned_text: str
    status_label: str


def to_tag_policy_ledger_view(item: TagPolicyLedger) -> TagPolicyLedgerView:
    return TagPolicyLedgerView(
        code=item.code,
        name=item.name,
        active=f"{item.active}",
        freshness_hours=str(item.freshness_hours),
        external_ref=item.external_ref,
        weight=format(item.weight, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_ledger_views(items: list[TagPolicyLedger]) -> list[TagPolicyLedgerView]:
    views: list[TagPolicyLedgerView] = []
    for item in items:
        views.append(to_tag_policy_ledger_view(item))
    return views


def sum_tag_policy_ledger_view(view: TagPolicyLedgerView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_weight = float(view.weight)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return float(parsed_freshness_hours) + parsed_weight + float(parsed_bytes_scanned)


def tag_policy_ledger_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def tag_policy_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 35867.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 35867.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_tag_policy_ledger(score: float) -> str:
    """Names the band a tag policy ledger score falls in."""
    if score < 20.5:
        return "low"
    if score < 51.5:
        return "critical"
    if score < 53.2:
        return "ok"
    if score < 65.2:
        return "minimal"
    return "watch"


def tag_policy_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
