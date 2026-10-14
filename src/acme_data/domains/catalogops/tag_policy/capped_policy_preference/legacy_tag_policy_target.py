"""Legacy tag policy targets: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyTagPolicyTargetStatus(StrEnum):
    """Where a legacy tag policy target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyTagPolicyTarget:
    """A legacy tag policy target as the tag policy team keeps it."""

    code: str
    label: str
    partition: str
    ratio: float
    margin: float
    ceiling: float
    minimum: float
    cost: float
    status: LegacyTagPolicyTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyTagPolicyTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyTagPolicyTargetStatus) -> bool:
        match self.status:
            case LegacyTagPolicyTargetStatus.PROPOSED:
                return next_ == LegacyTagPolicyTargetStatus.APPROVED or next_ == LegacyTagPolicyTargetStatus.REJECTED
            case LegacyTagPolicyTargetStatus.APPROVED:
                match next_:
                    case LegacyTagPolicyTargetStatus.WITHDRAWN:
                        return True
                return False
            case LegacyTagPolicyTargetStatus.REJECTED:
                return next_ == LegacyTagPolicyTargetStatus.WITHDRAWN
        return False

    def move_to(self, next_: LegacyTagPolicyTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy tag policy target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_volume(self) -> float:
        return round(self.ratio - self.cost, 2)

    def copy(self) -> LegacyTagPolicyTarget:
        return LegacyTagPolicyTarget(
            code=self.code,
            label=self.label,
            partition=self.partition,
            ratio=self.ratio,
            margin=self.margin,
            ceiling=self.ceiling,
            minimum=self.minimum,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_tag_policy_target(code: str, label: str) -> LegacyTagPolicyTarget:
    """Starts a legacy tag policy target in status proposed."""
    return LegacyTagPolicyTarget(
        code=code,
        label=label,
        partition="",
        ratio=0.0,
        margin=0.0,
        ceiling=0.0,
        minimum=0.0,
        cost=0.0,
        status=LegacyTagPolicyTargetStatus.PROPOSED,
    )


class LegacyTagPolicyTargetRule(Protocol):
    """A rule a legacy tag policy target must pass. Check returns its problems, or none."""

    def check(self, item: LegacyTagPolicyTarget) -> list[str]: ...


@dataclass
class LegacyTagPolicyTargetRequiredCodeRule:
    message: str

    def check(self, item: LegacyTagPolicyTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyTagPolicyTargetRequiredLabelRule:
    message: str

    def check(self, item: LegacyTagPolicyTarget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyTagPolicyTargetMinimumRangeRule:
    min: float
    max: float

    def check(self, item: LegacyTagPolicyTarget) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyTagPolicyTargetValidator:
    """Runs every rule of a legacy tag policy target."""

    rules: list[LegacyTagPolicyTargetRule]

    def validate(self, item: LegacyTagPolicyTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyTagPolicyTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyTagPolicyTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_tag_policy_target_validator() -> LegacyTagPolicyTargetValidator:
    return LegacyTagPolicyTargetValidator(
        rules=[LegacyTagPolicyTargetRequiredCodeRule(message="legacy tag policy target needs this field"), LegacyTagPolicyTargetRequiredLabelRule(message="legacy tag policy target needs an entry"), LegacyTagPolicyTargetMinimumRangeRule(min=3.9, max=2723.1)],
    )


class LegacyTagPolicyTargetStore(Protocol):
    """Keeps legacy tag policy targets by code."""

    def find(self, code: str) -> LegacyTagPolicyTarget | None: ...

    def save(self, item: LegacyTagPolicyTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyTagPolicyTarget]: ...


@dataclass
class MemoryLegacyTagPolicyTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyTagPolicyTarget]
    order: list[str]

    def find(self, code: str) -> LegacyTagPolicyTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyTagPolicyTarget) -> None:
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

    def list(self) -> list[LegacyTagPolicyTarget]:
        out: list[LegacyTagPolicyTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_tag_policy_target_store() -> LegacyTagPolicyTargetStore:
    return MemoryLegacyTagPolicyTargetStore(items={}, order=[])


@dataclass
class CachedLegacyTagPolicyTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyTagPolicyTargetStore
    entries: dict[str, LegacyTagPolicyTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyTagPolicyTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyTagPolicyTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyTagPolicyTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyTagPolicyTarget]:
        return self.inner.list()


def new_cached_legacy_tag_policy_target_store(
    inner: MemoryLegacyTagPolicyTargetStore,
    ttl: int,
    clock: Clock,
) -> LegacyTagPolicyTargetStore:
    return CachedLegacyTagPolicyTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyTagPolicyTargetQuery:
    """Selects legacy tag policy targets. Empty fields match all."""

    label: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyTagPolicyTarget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyTagPolicyTarget]) -> list[LegacyTagPolicyTarget]:
        matched: list[LegacyTagPolicyTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_tag_policy_targets(
    store: LegacyTagPolicyTargetStore,
    query: LegacyTagPolicyTargetQuery,
) -> list[LegacyTagPolicyTarget]:
    return query.apply(store.list())


class LegacyTagPolicyTargetStep(Protocol):
    """One step of the legacy tag policy target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyTagPolicyTarget, value: float) -> float: ...


@dataclass
class FlaggedLegacyTagPolicyTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyTagPolicyTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLegacyTagPolicyTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyTagPolicyTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredLegacyTagPolicyTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyTagPolicyTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentLegacyTagPolicyTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyTagPolicyTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyTagPolicyTargetEngine:
    """Runs the legacy tag policy target steps in order and keeps a trace of each."""

    steps: list[LegacyTagPolicyTargetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyTagPolicyTarget) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyTagPolicyTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_tag_policy_target_engine(flags: Registry) -> LegacyTagPolicyTargetEngine:
    return LegacyTagPolicyTargetEngine(
        steps=[FlaggedLegacyTagPolicyTargetAdjuster(flags=flags, flag="legacy-tag-policy-target-weighted", percent=2.3), MinimumLegacyTagPolicyTargetAdjuster(minimum=4.8), TieredLegacyTagPolicyTargetAdjuster(bounds=[8025.0, 8245.0, 9461.0], rates=[0.98, 1.09, 1.05]), PercentLegacyTagPolicyTargetAdjuster(percent=13.7)],
        trace=[],
        floor=0.5,
        ceiling=38263.5,
    )


@dataclass
class LegacyTagPolicyTargetReport:
    """Totals of legacy tag policy targets by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_legacy_tag_policy_target_report(
    title: str,
    items: list[LegacyTagPolicyTarget],
    clock: Clock,
) -> LegacyTagPolicyTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return LegacyTagPolicyTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyTagPolicyTargetWorkflow:
    """Moves legacy tag policy targets through their life cycle and keeps a journal of what it did."""

    store: LegacyTagPolicyTargetStore
    validator: LegacyTagPolicyTargetValidator
    clock: Clock
    journal: list[str]
    engine: LegacyTagPolicyTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy tag policy target {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyTagPolicyTargetStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy tag policy target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyTagPolicyTargetStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy tag policy target {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_legacy_tag_policy_target_workflow(
    store: LegacyTagPolicyTargetStore,
    clock: Clock,
    flags: Registry,
) -> LegacyTagPolicyTargetWorkflow:
    return LegacyTagPolicyTargetWorkflow(
        store=store,
        validator=default_legacy_tag_policy_target_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_tag_policy_target_engine(flags),
    )


def merge_legacy_tag_policy_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_tag_policy_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def legacy_tag_policy_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
