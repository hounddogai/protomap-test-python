"""Check run policies: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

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
from acme_data.kit.text import normalize, truncate


class CheckRunPolicyStatus(StrEnum):
    """Where a check run policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CheckRunPolicy:
    """The record of a check run policy and its current status."""

    code: str
    title: str
    unit: str
    threshold: float
    label: str
    status: CheckRunPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CheckRunPolicyStatus) -> bool:
        match self.status:
            case CheckRunPolicyStatus.DRAFT:
                match next_:
                    case CheckRunPolicyStatus.PENDING | CheckRunPolicyStatus.ACTIVE:
                        return True
                return False
            case CheckRunPolicyStatus.PENDING:
                return next_ == CheckRunPolicyStatus.CLOSED
            case CheckRunPolicyStatus.ACTIVE:
                match next_:
                    case CheckRunPolicyStatus.SUSPENDED | CheckRunPolicyStatus.CLOSED:
                        return True
                return False
            case CheckRunPolicyStatus.SUSPENDED:
                return next_ == CheckRunPolicyStatus.CLOSED
        return False

    def move_to(self, next_: CheckRunPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return self.threshold

    def copy(self) -> CheckRunPolicy:
        return CheckRunPolicy(
            code=self.code,
            title=self.title,
            unit=self.unit,
            threshold=self.threshold,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_check_run_policy(code: str, title: str) -> CheckRunPolicy:
    """Starts a check run policy in status draft."""
    return CheckRunPolicy(
        code=code,
        title=title,
        unit="",
        threshold=0.0,
        label="",
        status=CheckRunPolicyStatus.DRAFT,
    )


class CheckRunPolicyRule(Protocol):
    """A rule a check run policy must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunPolicy) -> list[str]: ...


@dataclass
class CheckRunPolicyCodePrefixRule:
    prefix: str

    def check(self, item: CheckRunPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CheckRunPolicyRequiredTitleRule:
    message: str

    def check(self, item: CheckRunPolicy) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunPolicyRequiredLabelRule:
    message: str

    def check(self, item: CheckRunPolicy) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunPolicyThresholdRangeRule:
    min: float
    max: float

    def check(self, item: CheckRunPolicy) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class CheckRunPolicyCodeLengthRule:
    max_length: int

    def check(self, item: CheckRunPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunPolicyRequiredUnitRule:
    message: str

    def check(self, item: CheckRunPolicy) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunPolicyValidator:
    """Runs every rule of a check run policy."""

    rules: list[CheckRunPolicyRule]

    def validate(self, item: CheckRunPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CheckRunPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_policy_validator() -> CheckRunPolicyValidator:
    return CheckRunPolicyValidator(
        rules=[CheckRunPolicyCodePrefixRule(prefix="Q"), CheckRunPolicyRequiredTitleRule(message="check run policy needs a value"), CheckRunPolicyRequiredLabelRule(message="check run policy needs an entry"), CheckRunPolicyThresholdRangeRule(min=2.3, max=4673.7), CheckRunPolicyCodeLengthRule(max_length=64), CheckRunPolicyRequiredUnitRule(message="check run policy needs an entry")],
    )


class CheckRunPolicyStore(Protocol):
    """Keeps check run policies by code."""

    def find(self, code: str) -> CheckRunPolicy | None: ...

    def save(self, item: CheckRunPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunPolicy]: ...


@dataclass
class MemoryCheckRunPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunPolicy]
    order: list[str]

    def find(self, code: str) -> CheckRunPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunPolicy) -> None:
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

    def list(self) -> list[CheckRunPolicy]:
        out: list[CheckRunPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_policy_store() -> CheckRunPolicyStore:
    return MemoryCheckRunPolicyStore(items={}, order=[])


@dataclass
class CachedCheckRunPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunPolicyStore
    entries: dict[str, CheckRunPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunPolicy]:
        return self.inner.list()


def new_cached_check_run_policy_store(
    inner: MemoryCheckRunPolicyStore,
    ttl: int,
    clock: Clock,
) -> CheckRunPolicyStore:
    return CachedCheckRunPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunPolicyQuery:
    """Selects check run policies. Empty fields match all."""

    unit: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunPolicy) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunPolicy]) -> list[CheckRunPolicy]:
        matched: list[CheckRunPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_policies(store: CheckRunPolicyStore, query: CheckRunPolicyQuery) -> list[CheckRunPolicy]:
    return query.apply(store.list())


class CheckRunPolicyStep(Protocol):
    """One step of the check run policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunPolicy, value: float) -> float: ...


@dataclass
class RoundingCheckRunPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CheckRunPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class UnitCheckRunPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: CheckRunPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedCheckRunPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CheckRunPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CheckRunPolicyThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: CheckRunPolicy, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class PercentCheckRunPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CheckRunPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCheckRunPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CheckRunPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CheckRunPolicyEngine:
    """Runs the check run policy steps in order and keeps a trace of each."""

    steps: list[CheckRunPolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CheckRunPolicy) -> float:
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

    def evaluate_all(self, items: list[CheckRunPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_check_run_policy_engine(flags: Registry) -> CheckRunPolicyEngine:
    return CheckRunPolicyEngine(
        steps=[RoundingCheckRunPolicyAdjuster(step=5.0), UnitCheckRunPolicyAdjuster(factors={"north": 0.72, "central": 1.23, "south": 0.83}), FlaggedCheckRunPolicyAdjuster(flags=flags, flag="check-run-policy-strict", percent=6.4), CheckRunPolicyThresholdOffsetAdjuster(weight=0.87), PercentCheckRunPolicyAdjuster(percent=-19.1), MinimumCheckRunPolicyAdjuster(minimum=29.0)],
        trace=[],
        floor=2.0,
        ceiling=12264.5,
    )


@dataclass
class CheckRunPolicyView:
    """How screens and exports show a check run policy."""

    code: str
    title_text: str
    unit: str
    threshold_text: str
    label: str
    status_label: str


def to_check_run_policy_view(item: CheckRunPolicy) -> CheckRunPolicyView:
    return CheckRunPolicyView(
        code=item.code,
        title_text=truncate(item.title, 40),
        unit=item.unit,
        threshold_text=format(item.threshold, ".2f"),
        label=item.label,
        status_label=f"{item.status}".upper(),
    )


def to_check_run_policy_views(items: list[CheckRunPolicy]) -> list[CheckRunPolicyView]:
    views: list[CheckRunPolicyView] = []
    for item in items:
        views.append(to_check_run_policy_view(item))
    return views


def sum_check_run_policy_view(view: CheckRunPolicyView) -> float:
    parsed_threshold = float(view.threshold_text)
    return parsed_threshold


@dataclass
class CheckRunPolicyReport:
    """Totals of check run policies by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_check_run_policy_report(title: str, items: list[CheckRunPolicy], clock: Clock) -> CheckRunPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return CheckRunPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CheckRunPolicyCoordinator:
    """Moves check run policies through their life cycle and keeps a journal of what it did."""

    store: CheckRunPolicyStore
    validator: CheckRunPolicyValidator
    clock: Clock
    journal: list[str]
    engine: CheckRunPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(CheckRunPolicyStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CheckRunPolicyStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run policy {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_check_run_policy_coordinator(
    store: CheckRunPolicyStore,
    clock: Clock,
    flags: Registry,
) -> CheckRunPolicyCoordinator:
    return CheckRunPolicyCoordinator(
        store=store,
        validator=default_check_run_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_check_run_policy_engine(flags),
    )


def classify_check_run_policy(score: float) -> str:
    """Names the band a check run policy score falls in."""
    if score < 7.9:
        return "medium"
    if score < 50.0:
        return "low"
    return "minimal"


def probe_check_run_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("check-run-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def check_run_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
