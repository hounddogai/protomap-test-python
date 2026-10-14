"""Weighted training run policies: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedTrainingRunPolicyStatus(StrEnum):
    """Where a weighted training run policy is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedTrainingRunPolicy:
    """A weighted training run policy. Its code is unique within a tenant."""

    code: str
    label: str
    model_id: str
    owner_team: str
    sample_rate: float
    maximum: float
    description: str
    title: str
    amount: float
    status: WeightedTrainingRunPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedTrainingRunPolicyStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedTrainingRunPolicyStatus) -> bool:
        match self.status:
            case WeightedTrainingRunPolicyStatus.IDLE:
                return next_ == WeightedTrainingRunPolicyStatus.WARMING or next_ == WeightedTrainingRunPolicyStatus.READY
            case WeightedTrainingRunPolicyStatus.WARMING:
                return next_ == WeightedTrainingRunPolicyStatus.DRAINING
            case WeightedTrainingRunPolicyStatus.READY:
                match next_:
                    case WeightedTrainingRunPolicyStatus.STOPPED:
                        return True
                return False
            case WeightedTrainingRunPolicyStatus.DRAINING:
                return next_ == WeightedTrainingRunPolicyStatus.STOPPED
        return False

    def move_to(self, next_: WeightedTrainingRunPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted training run policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_exposure(self) -> float:
        return round(self.maximum - self.sample_rate, 2)

    def copy(self) -> WeightedTrainingRunPolicy:
        return WeightedTrainingRunPolicy(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            owner_team=self.owner_team,
            sample_rate=self.sample_rate,
            maximum=self.maximum,
            description=self.description,
            title=self.title,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_weighted_training_run_policy(code: str, label: str) -> WeightedTrainingRunPolicy:
    """Starts a weighted training run policy in status idle."""
    return WeightedTrainingRunPolicy(
        code=code,
        label=label,
        model_id="",
        owner_team="",
        sample_rate=0.0,
        maximum=0.0,
        description="",
        title="",
        amount=0.0,
        status=WeightedTrainingRunPolicyStatus.IDLE,
    )


class WeightedTrainingRunPolicyRule(Protocol):
    """A rule a weighted training run policy must pass. Check returns its problems, or none."""

    def check(self, item: WeightedTrainingRunPolicy) -> list[str]: ...


@dataclass
class WeightedTrainingRunPolicyRequiredLabelRule:
    message: str

    def check(self, item: WeightedTrainingRunPolicy) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedTrainingRunPolicyOwnerTeamLengthRule:
    max_length: int

    def check(self, item: WeightedTrainingRunPolicy) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedTrainingRunPolicyRequiredCodeRule:
    message: str

    def check(self, item: WeightedTrainingRunPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedTrainingRunPolicyAllowedCodeRule:
    allowed: list[str]

    def check(self, item: WeightedTrainingRunPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class WeightedTrainingRunPolicyMaximumRangeRule:
    min: float
    max: float

    def check(self, item: WeightedTrainingRunPolicy) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class WeightedTrainingRunPolicyCodePrefixRule:
    prefix: str

    def check(self, item: WeightedTrainingRunPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedTrainingRunPolicyValidator:
    """Runs every rule of a weighted training run policy."""

    rules: list[WeightedTrainingRunPolicyRule]

    def validate(self, item: WeightedTrainingRunPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedTrainingRunPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedTrainingRunPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_training_run_policy_validator() -> WeightedTrainingRunPolicyValidator:
    return WeightedTrainingRunPolicyValidator(
        rules=[WeightedTrainingRunPolicyRequiredLabelRule(message="weighted training run policy needs an entry"), WeightedTrainingRunPolicyOwnerTeamLengthRule(max_length=64), WeightedTrainingRunPolicyRequiredCodeRule(message="weighted training run policy needs an entry"), WeightedTrainingRunPolicyAllowedCodeRule(allowed=[]), WeightedTrainingRunPolicyMaximumRangeRule(min=8.9, max=2908.4), WeightedTrainingRunPolicyCodePrefixRule(prefix="REF")],
    )


class WeightedTrainingRunPolicyStore(Protocol):
    """Keeps weighted training run policies by code."""

    def find(self, code: str) -> WeightedTrainingRunPolicy | None: ...

    def save(self, item: WeightedTrainingRunPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedTrainingRunPolicy]: ...


@dataclass
class MemoryWeightedTrainingRunPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedTrainingRunPolicy]
    order: list[str]

    def find(self, code: str) -> WeightedTrainingRunPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedTrainingRunPolicy) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[WeightedTrainingRunPolicy]:
        out: list[WeightedTrainingRunPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_training_run_policy_store() -> WeightedTrainingRunPolicyStore:
    return MemoryWeightedTrainingRunPolicyStore(items={}, order=[])


@dataclass
class CachedWeightedTrainingRunPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedTrainingRunPolicyStore
    entries: dict[str, WeightedTrainingRunPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedTrainingRunPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedTrainingRunPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedTrainingRunPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedTrainingRunPolicy]:
        return self.inner.list()


def new_cached_weighted_training_run_policy_store(
    inner: MemoryWeightedTrainingRunPolicyStore,
    ttl: int,
    clock: Clock,
) -> WeightedTrainingRunPolicyStore:
    return CachedWeightedTrainingRunPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedTrainingRunPolicyQuery:
    """Selects weighted training run policies. Empty fields match all."""

    owner_team: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedTrainingRunPolicy) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedTrainingRunPolicy]) -> list[WeightedTrainingRunPolicy]:
        matched: list[WeightedTrainingRunPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_training_run_policies(
    store: WeightedTrainingRunPolicyStore,
    query: WeightedTrainingRunPolicyQuery,
) -> list[WeightedTrainingRunPolicy]:
    return query.apply(store.list())


class WeightedTrainingRunPolicyFactor(Protocol):
    """One step of the weighted training run policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedTrainingRunPolicy, value: float) -> float: ...


@dataclass
class PercentWeightedTrainingRunPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedTrainingRunPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedWeightedTrainingRunPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedTrainingRunPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedTrainingRunPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedTrainingRunPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingWeightedTrainingRunPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedTrainingRunPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapWeightedTrainingRunPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedTrainingRunPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedTrainingRunPolicyEngine:
    """Runs the weighted training run policy steps in order and keeps a trace of each."""

    steps: list[WeightedTrainingRunPolicyFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedTrainingRunPolicy) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[WeightedTrainingRunPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_training_run_policy_engine(flags: Registry) -> WeightedTrainingRunPolicyEngine:
    return WeightedTrainingRunPolicyEngine(
        steps=[PercentWeightedTrainingRunPolicyAdjuster(percent=17.3), FlaggedWeightedTrainingRunPolicyAdjuster(flags=flags, flag="weighted-training-run-policy-scheduled", percent=0.3), MinimumWeightedTrainingRunPolicyAdjuster(minimum=16.0), RoundingWeightedTrainingRunPolicyAdjuster(step=0.05), CapWeightedTrainingRunPolicyAdjuster(cap=22379.0)],
        trace=[],
        floor=0.0,
        ceiling=72058.9,
    )


@dataclass
class WeightedTrainingRunPolicyReport:
    """Totals of weighted training run policies by owner team."""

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


def build_weighted_training_run_policy_report(
    title: str,
    items: list[WeightedTrainingRunPolicy],
    clock: Clock,
) -> WeightedTrainingRunPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return WeightedTrainingRunPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_weighted_training_run_policy_code(code: str) -> str:
    """Puts a weighted training run policy code in its canonical WTRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WTRP-"):
        return clean
    return f"WTRP-{clean.replace(' ', '-')}"


def weighted_training_run_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_weighted_training_run_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-training-run-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_training_run_policy_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
