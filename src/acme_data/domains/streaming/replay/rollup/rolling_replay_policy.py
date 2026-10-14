"""Rolling replay policies: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingReplayPolicyStatus(StrEnum):
    """Where a rolling replay policy is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollingReplayPolicy:
    """A rolling replay policy. Its code is unique within a tenant."""

    code: str
    name: str
    drift: float
    limit: int
    job_id: str
    owner_team: str
    model_id: str
    weight: float
    visible: bool
    status: RollingReplayPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingReplayPolicyStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollingReplayPolicyStatus) -> bool:
        match self.status:
            case RollingReplayPolicyStatus.IDLE:
                match next_:
                    case RollingReplayPolicyStatus.READY | RollingReplayPolicyStatus.STOPPED:
                        return True
                return False
            case RollingReplayPolicyStatus.WARMING:
                return next_ == RollingReplayPolicyStatus.READY or next_ == RollingReplayPolicyStatus.STOPPED
            case RollingReplayPolicyStatus.READY:
                match next_:
                    case RollingReplayPolicyStatus.DRAINING | RollingReplayPolicyStatus.STOPPED:
                        return True
                return False
            case RollingReplayPolicyStatus.DRAINING:
                match next_:
                    case RollingReplayPolicyStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingReplayPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling replay policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_volume(self) -> float:
        return round(self.weight - float(self.limit), 2)

    def copy(self) -> RollingReplayPolicy:
        return RollingReplayPolicy(
            code=self.code,
            name=self.name,
            drift=self.drift,
            limit=self.limit,
            job_id=self.job_id,
            owner_team=self.owner_team,
            model_id=self.model_id,
            weight=self.weight,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_rolling_replay_policy(code: str, name: str) -> RollingReplayPolicy:
    """Starts a rolling replay policy in status idle."""
    return RollingReplayPolicy(
        code=code,
        name=name,
        drift=0.0,
        limit=0,
        job_id="",
        owner_team="",
        model_id="",
        weight=0.0,
        visible=False,
        status=RollingReplayPolicyStatus.IDLE,
    )


class RollingReplayPolicyRule(Protocol):
    """A rule a rolling replay policy must pass. Check returns its problems, or none."""

    def check(self, item: RollingReplayPolicy) -> list[str]: ...


@dataclass
class RollingReplayPolicyOwnerTeamLengthRule:
    max_length: int

    def check(self, item: RollingReplayPolicy) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingReplayPolicyLimitRangeRule:
    min: int
    max: int

    def check(self, item: RollingReplayPolicy) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class RollingReplayPolicyWeightRangeRule:
    min: float
    max: float

    def check(self, item: RollingReplayPolicy) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class RollingReplayPolicyValidator:
    """Runs every rule of a rolling replay policy."""

    rules: list[RollingReplayPolicyRule]

    def validate(self, item: RollingReplayPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingReplayPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingReplayPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_replay_policy_validator() -> RollingReplayPolicyValidator:
    return RollingReplayPolicyValidator(
        rules=[RollingReplayPolicyOwnerTeamLengthRule(max_length=80), RollingReplayPolicyLimitRangeRule(min=1000, max=3600), RollingReplayPolicyWeightRangeRule(min=4.5, max=1630.5)],
    )


class RollingReplayPolicyModifier(Protocol):
    """One step of the rolling replay policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingReplayPolicy, value: float) -> float: ...


@dataclass
class OwnerTeamRollingReplayPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: RollingReplayPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingReplayPolicyWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: RollingReplayPolicy, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class PercentRollingReplayPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingReplayPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingReplayPolicyEngine:
    """Runs the rolling replay policy steps in order and keeps a trace of each."""

    steps: list[RollingReplayPolicyModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingReplayPolicy) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[RollingReplayPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_replay_policy_engine() -> RollingReplayPolicyEngine:
    return RollingReplayPolicyEngine(
        steps=[OwnerTeamRollingReplayPolicyAdjuster(factors={"retail": 0.84, "east": 1.14}), RollingReplayPolicyWeightOffsetAdjuster(weight=0.13), PercentRollingReplayPolicyAdjuster(percent=-23.0)],
        trace=[],
        floor=0.9,
        ceiling=56314.5,
    )


@dataclass
class RollingReplayPolicyReport:
    """Totals of rolling replay policies by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_rolling_replay_policy_report(
    title: str,
    items: list[RollingReplayPolicy],
    clock: Clock,
) -> RollingReplayPolicyReport:
    groups: dict[str, list[RollingReplayPolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingReplayPolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return RollingReplayPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_replay_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_rolling_replay_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-replay-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
