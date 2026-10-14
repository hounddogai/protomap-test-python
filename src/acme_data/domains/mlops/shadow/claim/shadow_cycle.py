"""Shadow cycles: the record, its validation rules, stores, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.quota.rolling_deployment_claim import (
    RollingDeploymentClaim,
    rolling_deployment_claim_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ShadowCycleStatus(StrEnum):
    """Where a shadow cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ShadowCycle:
    """A shadow cycle as the shadow team keeps it."""

    code: str
    label: str
    minimum: float
    external_ref: str
    freshness_hours: int
    feature_name: str
    status: ShadowCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ShadowCycleStatus) -> bool:
        match self.status:
            case ShadowCycleStatus.PROPOSED:
                return next_ == ShadowCycleStatus.APPROVED or next_ == ShadowCycleStatus.REJECTED
            case ShadowCycleStatus.APPROVED:
                return next_ == ShadowCycleStatus.REJECTED or next_ == ShadowCycleStatus.WITHDRAWN
            case ShadowCycleStatus.REJECTED:
                return next_ == ShadowCycleStatus.WITHDRAWN
        return False

    def move_to(self, next_: ShadowCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_volume(self) -> float:
        return round(float(self.freshness_hours) + self.minimum, 2)

    def copy(self) -> ShadowCycle:
        return ShadowCycle(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            external_ref=self.external_ref,
            freshness_hours=self.freshness_hours,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_shadow_cycle(code: str, label: str) -> ShadowCycle:
    """Starts a shadow cycle in status proposed."""
    return ShadowCycle(
        code=code,
        label=label,
        minimum=0.0,
        external_ref="",
        freshness_hours=0,
        feature_name="",
        status=ShadowCycleStatus.PROPOSED,
    )


class ShadowCycleRule(Protocol):
    """A rule a shadow cycle must pass. Check returns its problems, or none."""

    def check(self, item: ShadowCycle) -> list[str]: ...


@dataclass
class ShadowCycleMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ShadowCycle) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ShadowCycleLabelLengthRule:
    max_length: int

    def check(self, item: ShadowCycle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowCycleRequiredFeatureNameRule:
    message: str

    def check(self, item: ShadowCycle) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowCycleRequiredExternalRefRule:
    message: str

    def check(self, item: ShadowCycle) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowCycleAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: ShadowCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is below minimum"]
        return []


@dataclass
class ShadowCycleValidator:
    """Runs every rule of a shadow cycle."""

    rules: list[ShadowCycleRule]

    def validate(self, item: ShadowCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ShadowCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_cycle_validator() -> ShadowCycleValidator:
    return ShadowCycleValidator(
        rules=[ShadowCycleMinimumRangeRule(min=3.6, max=4035.5), ShadowCycleLabelLengthRule(max_length=3600), ShadowCycleRequiredFeatureNameRule(message="shadow cycle needs an entry"), ShadowCycleRequiredExternalRefRule(message="shadow cycle needs an entry"), ShadowCycleAllowedExternalRefRule(allowed=["primary", "default", "adaptive"])],
    )


class ShadowCycleStore(Protocol):
    """Keeps shadow cycles by code."""

    def find(self, code: str) -> ShadowCycle | None: ...

    def save(self, item: ShadowCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowCycle]: ...


@dataclass
class MemoryShadowCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowCycle]
    order: list[str]

    def find(self, code: str) -> ShadowCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowCycle) -> None:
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

    def list(self) -> list[ShadowCycle]:
        out: list[ShadowCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_cycle_store() -> ShadowCycleStore:
    return MemoryShadowCycleStore(items={}, order=[])


@dataclass
class CachedShadowCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowCycleStore
    entries: dict[str, ShadowCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowCycle]:
        return self.inner.list()


def new_cached_shadow_cycle_store(inner: MemoryShadowCycleStore, ttl: int, clock: Clock) -> ShadowCycleStore:
    return CachedShadowCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowCycleQuery:
    """Selects shadow cycles. Empty fields match all."""

    label: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowCycle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowCycle]) -> list[ShadowCycle]:
        matched: list[ShadowCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_cycles(store: ShadowCycleStore, query: ShadowCycleQuery) -> list[ShadowCycle]:
    return query.apply(store.list())


class ShadowCycleFactor(Protocol):
    """One step of the shadow cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowCycle, value: float) -> float: ...


@dataclass
class RoundingShadowCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ShadowCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapShadowCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ShadowCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelShadowCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ShadowCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumShadowCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ShadowCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ShadowCycleEngine:
    """Runs the shadow cycle steps in order and keeps a trace of each."""

    steps: list[ShadowCycleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ShadowCycle) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ShadowCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_shadow_cycle_engine() -> ShadowCycleEngine:
    return ShadowCycleEngine(
        steps=[RoundingShadowCycleAdjuster(step=1.0), CapShadowCycleAdjuster(cap=5153.0), LabelShadowCycleAdjuster(factors={"north": 1.11, "central": 1.03}), MinimumShadowCycleAdjuster(minimum=39.7)],
        trace=[],
        floor=3.2,
        ceiling=31439.1,
    )


@dataclass
class ShadowCycleView:
    """How screens and exports show a shadow cycle."""

    code_text: str
    label: str
    minimum: str
    external_ref: str
    freshness_hours_text: str
    feature_name: str
    status_label: str


def to_shadow_cycle_view(item: ShadowCycle) -> ShadowCycleView:
    return ShadowCycleView(
        code_text=truncate(item.code, 120),
        label=truncate(item.label, 40),
        minimum=format(item.minimum, ".2f"),
        external_ref=item.external_ref,
        freshness_hours_text=str(item.freshness_hours),
        feature_name=truncate(item.feature_name, 120),
        status_label=f"{item.status}".upper(),
    )


def to_shadow_cycle_views(items: list[ShadowCycle]) -> list[ShadowCycleView]:
    views: list[ShadowCycleView] = []
    for item in items:
        views.append(to_shadow_cycle_view(item))
    return views


def sum_shadow_cycle_view(view: ShadowCycleView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return parsed_minimum + float(parsed_freshness_hours)


@dataclass
class ShadowCycleReport:
    """Totals of shadow cycles by label."""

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


def build_shadow_cycle_report(title: str, items: list[ShadowCycle], clock: Clock) -> ShadowCycleReport:
    groups: dict[str, list[ShadowCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ShadowCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return ShadowCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_shadow_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("shadow-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def shadow_cycle_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def shadow_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def normalize_shadow_cycle_code(code: str) -> str:
    """Puts a shadow cycle code in its canonical SC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SC-"):
        return clean
    return f"SC-{clean.replace(' ', '-')}"


def summarize_rolling_deployment_claims_for_cycle(items: list[RollingDeploymentClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_shadow_cycles_from_claim(items: list[RollingDeploymentClaim]) -> list[ShadowCycle]:
    out: list[ShadowCycle] = []
    for item in items:
        derived = new_shadow_cycle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_shadow_cycle(item: ShadowCycle) -> float:
    return rolling_deployment_claim_weight(9, True)
