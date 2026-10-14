"""Legacy audit targets: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyAuditTargetStatus(StrEnum):
    """Where a legacy audit target is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyAuditTarget:
    """A legacy audit target as the audit team keeps it."""

    code: str
    title: str
    dataset_id: str
    pinned: bool
    quantity: int
    owner_id: str
    channel: str
    rate: float
    status: LegacyAuditTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyAuditTargetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyAuditTargetStatus) -> bool:
        match self.status:
            case LegacyAuditTargetStatus.REQUESTED:
                return next_ == LegacyAuditTargetStatus.GRANTED or next_ == LegacyAuditTargetStatus.REVOKED
            case LegacyAuditTargetStatus.GRANTED:
                return next_ == LegacyAuditTargetStatus.EXPIRED
            case LegacyAuditTargetStatus.REVOKED:
                match next_:
                    case LegacyAuditTargetStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyAuditTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy audit target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy audit target'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.rate * float(self.quantity), 2)

    def copy(self) -> LegacyAuditTarget:
        return LegacyAuditTarget(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            pinned=self.pinned,
            quantity=self.quantity,
            owner_id=self.owner_id,
            channel=self.channel,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_legacy_audit_target(code: str, title: str) -> LegacyAuditTarget:
    """Starts a legacy audit target in status requested."""
    return LegacyAuditTarget(
        code=code,
        title=title,
        dataset_id="",
        pinned=False,
        quantity=0,
        owner_id="",
        channel="",
        rate=0.0,
        status=LegacyAuditTargetStatus.REQUESTED,
    )


class LegacyAuditTargetRule(Protocol):
    """A rule a legacy audit target must pass. Check returns its problems, or none."""

    def check(self, item: LegacyAuditTarget) -> list[str]: ...


@dataclass
class LegacyAuditTargetRequiredOwnerIdRule:
    message: str

    def check(self, item: LegacyAuditTarget) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyAuditTargetPinnedGuardRule:
    limit: int

    def check(self, item: LegacyAuditTarget) -> list[str]:
        if item.pinned and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while pinned"]
        return []


@dataclass
class LegacyAuditTargetAllowedTitleRule:
    allowed: list[str]

    def check(self, item: LegacyAuditTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is inconsistent"]
        return []


@dataclass
class LegacyAuditTargetValidator:
    """Runs every rule of a legacy audit target."""

    rules: list[LegacyAuditTargetRule]

    def validate(self, item: LegacyAuditTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyAuditTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyAuditTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_audit_target_validator() -> LegacyAuditTargetValidator:
    return LegacyAuditTargetValidator(
        rules=[LegacyAuditTargetRequiredOwnerIdRule(message="legacy audit target needs a value"), LegacyAuditTargetPinnedGuardRule(limit=32), LegacyAuditTargetAllowedTitleRule(allowed=["lenient"])],
    )


class LegacyAuditTargetAdjuster(Protocol):
    """One step of the legacy audit target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyAuditTarget, value: float) -> float: ...


@dataclass
class RoundingLegacyAuditTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyAuditTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ChannelLegacyAuditTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: LegacyAuditTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapLegacyAuditTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyAuditTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyAuditTargetEngine:
    """Runs the legacy audit target steps in order and keeps a trace of each."""

    steps: list[LegacyAuditTargetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyAuditTarget) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyAuditTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_audit_target_engine() -> LegacyAuditTargetEngine:
    return LegacyAuditTargetEngine(
        steps=[RoundingLegacyAuditTargetAdjuster(step=0.05), ChannelLegacyAuditTargetAdjuster(factors={"west": 1.23, "online": 0.92}), CapLegacyAuditTargetAdjuster(cap=36122.0)],
        trace=[],
        floor=0.1,
        ceiling=47532.0,
    )


@dataclass
class LegacyAuditTargetReport:
    """Totals of legacy audit targets by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_legacy_audit_target_report(
    title: str,
    items: list[LegacyAuditTarget],
    clock: Clock,
) -> LegacyAuditTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return LegacyAuditTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_audit_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def probe_legacy_audit_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-audit-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
