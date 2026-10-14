"""Legacy partition plan policies: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyPartitionPlanPolicyStatus(StrEnum):
    """Where a legacy partition plan policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyPartitionPlanPolicy:
    """A legacy partition plan policy. Its code is unique within a tenant."""

    code: str
    label: str
    margin: float
    floor_value: float
    drift: float
    channel: str
    status: LegacyPartitionPlanPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyPartitionPlanPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyPartitionPlanPolicyStatus) -> bool:
        match self.status:
            case LegacyPartitionPlanPolicyStatus.DRAFT:
                match next_:
                    case LegacyPartitionPlanPolicyStatus.ACTIVE | LegacyPartitionPlanPolicyStatus.SUSPENDED:
                        return True
                return False
            case LegacyPartitionPlanPolicyStatus.PENDING:
                return next_ == LegacyPartitionPlanPolicyStatus.CLOSED
            case LegacyPartitionPlanPolicyStatus.ACTIVE:
                return next_ == LegacyPartitionPlanPolicyStatus.SUSPENDED or next_ == LegacyPartitionPlanPolicyStatus.CLOSED
            case LegacyPartitionPlanPolicyStatus.SUSPENDED:
                return next_ == LegacyPartitionPlanPolicyStatus.CLOSED
        return False

    def move_to(self, next_: LegacyPartitionPlanPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy partition plan policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_total(self) -> float:
        return round(self.floor_value - self.margin, 2)

    def copy(self) -> LegacyPartitionPlanPolicy:
        return LegacyPartitionPlanPolicy(
            code=self.code,
            label=self.label,
            margin=self.margin,
            floor_value=self.floor_value,
            drift=self.drift,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_legacy_partition_plan_policy(code: str, label: str) -> LegacyPartitionPlanPolicy:
    """Starts a legacy partition plan policy in status draft."""
    return LegacyPartitionPlanPolicy(
        code=code,
        label=label,
        margin=0.0,
        floor_value=0.0,
        drift=0.0,
        channel="",
        status=LegacyPartitionPlanPolicyStatus.DRAFT,
    )


class LegacyPartitionPlanPolicyRule(Protocol):
    """A rule a legacy partition plan policy must pass. Check returns its problems, or none."""

    def check(self, item: LegacyPartitionPlanPolicy) -> list[str]: ...


@dataclass
class LegacyPartitionPlanPolicyDriftRangeRule:
    min: float
    max: float

    def check(self, item: LegacyPartitionPlanPolicy) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyPartitionPlanPolicyAllowedLabelRule:
    allowed: list[str]

    def check(self, item: LegacyPartitionPlanPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is above maximum"]
        return []


@dataclass
class LegacyPartitionPlanPolicyLabelLengthRule:
    max_length: int

    def check(self, item: LegacyPartitionPlanPolicy) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyPartitionPlanPolicyValidator:
    """Runs every rule of a legacy partition plan policy."""

    rules: list[LegacyPartitionPlanPolicyRule]

    def validate(self, item: LegacyPartitionPlanPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyPartitionPlanPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyPartitionPlanPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_partition_plan_policy_validator() -> LegacyPartitionPlanPolicyValidator:
    return LegacyPartitionPlanPolicyValidator(
        rules=[LegacyPartitionPlanPolicyDriftRangeRule(min=9.3, max=1377.3), LegacyPartitionPlanPolicyAllowedLabelRule(allowed=["pending"]), LegacyPartitionPlanPolicyLabelLengthRule(max_length=1000)],
    )


class LegacyPartitionPlanPolicyStore(Protocol):
    """Keeps legacy partition plan policies by code."""

    def find(self, code: str) -> LegacyPartitionPlanPolicy | None: ...

    def save(self, item: LegacyPartitionPlanPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyPartitionPlanPolicy]: ...


@dataclass
class MemoryLegacyPartitionPlanPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyPartitionPlanPolicy]
    order: list[str]

    def find(self, code: str) -> LegacyPartitionPlanPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyPartitionPlanPolicy) -> None:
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

    def list(self) -> list[LegacyPartitionPlanPolicy]:
        out: list[LegacyPartitionPlanPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_partition_plan_policy_store() -> LegacyPartitionPlanPolicyStore:
    return MemoryLegacyPartitionPlanPolicyStore(items={}, order=[])


@dataclass
class CachedLegacyPartitionPlanPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyPartitionPlanPolicyStore
    entries: dict[str, LegacyPartitionPlanPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyPartitionPlanPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyPartitionPlanPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyPartitionPlanPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyPartitionPlanPolicy]:
        return self.inner.list()


def new_cached_legacy_partition_plan_policy_store(
    inner: MemoryLegacyPartitionPlanPolicyStore,
    ttl: int,
    clock: Clock,
) -> LegacyPartitionPlanPolicyStore:
    return CachedLegacyPartitionPlanPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyPartitionPlanPolicyQuery:
    """Selects legacy partition plan policies. Empty fields match all."""

    channel: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyPartitionPlanPolicy) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyPartitionPlanPolicy]) -> list[LegacyPartitionPlanPolicy]:
        matched: list[LegacyPartitionPlanPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_partition_plan_policies(
    store: LegacyPartitionPlanPolicyStore,
    query: LegacyPartitionPlanPolicyQuery,
) -> list[LegacyPartitionPlanPolicy]:
    return query.apply(store.list())


class LegacyPartitionPlanPolicyAdjuster(Protocol):
    """One step of the legacy partition plan policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyPartitionPlanPolicy, value: float) -> float: ...


@dataclass
class FlaggedLegacyPartitionPlanPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyPartitionPlanPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacyPartitionPlanPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyPartitionPlanPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentLegacyPartitionPlanPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyPartitionPlanPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyPartitionPlanPolicyEngine:
    """Runs the legacy partition plan policy steps in order and keeps a trace of each."""

    steps: list[LegacyPartitionPlanPolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyPartitionPlanPolicy) -> float:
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

    def evaluate_all(self, items: list[LegacyPartitionPlanPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_partition_plan_policy_engine(flags: Registry) -> LegacyPartitionPlanPolicyEngine:
    return LegacyPartitionPlanPolicyEngine(
        steps=[FlaggedLegacyPartitionPlanPolicyAdjuster(flags=flags, flag="legacy-partition-plan-policy-primary", percent=-2.6), CapLegacyPartitionPlanPolicyAdjuster(cap=9477.0), PercentLegacyPartitionPlanPolicyAdjuster(percent=-10.0)],
        trace=[],
        floor=3.7,
        ceiling=91695.5,
    )


@dataclass
class LegacyPartitionPlanPolicyView:
    """How screens and exports show a legacy partition plan policy."""

    code: str
    label: str
    margin: str
    floor_value: str
    drift_text: str
    channel: str
    status_label: str


def to_legacy_partition_plan_policy_view(item: LegacyPartitionPlanPolicy) -> LegacyPartitionPlanPolicyView:
    return LegacyPartitionPlanPolicyView(
        code=truncate(item.code, 80),
        label=item.label,
        margin=format(item.margin, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        drift_text=format(item.drift, ".2f"),
        channel=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_partition_plan_policy_views(
    items: list[LegacyPartitionPlanPolicy],
) -> list[LegacyPartitionPlanPolicyView]:
    views: list[LegacyPartitionPlanPolicyView] = []
    for item in items:
        views.append(to_legacy_partition_plan_policy_view(item))
    return views


def sum_legacy_partition_plan_policy_view(view: LegacyPartitionPlanPolicyView) -> float:
    parsed_margin = float(view.margin)
    parsed_floor_value = float(view.floor_value)
    parsed_drift = float(view.drift_text)
    return parsed_margin + parsed_floor_value + parsed_drift


@dataclass
class LegacyPartitionPlanPolicyReport:
    """Totals of legacy partition plan policies by channel."""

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


def build_legacy_partition_plan_policy_report(
    title: str,
    items: list[LegacyPartitionPlanPolicy],
    clock: Clock,
) -> LegacyPartitionPlanPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return LegacyPartitionPlanPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyPartitionPlanPolicyManager:
    """Moves legacy partition plan policies through their life cycle and keeps a journal of what it did."""

    store: LegacyPartitionPlanPolicyStore
    validator: LegacyPartitionPlanPolicyValidator
    clock: Clock
    journal: list[str]
    engine: LegacyPartitionPlanPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy partition plan policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyPartitionPlanPolicyStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy partition plan policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyPartitionPlanPolicyStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy partition plan policy {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_legacy_partition_plan_policy_manager(
    store: LegacyPartitionPlanPolicyStore,
    clock: Clock,
    flags: Registry,
) -> LegacyPartitionPlanPolicyManager:
    return LegacyPartitionPlanPolicyManager(
        store=store,
        validator=default_legacy_partition_plan_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_partition_plan_policy_engine(flags),
    )


def legacy_partition_plan_policy_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_legacy_partition_plan_policy_code(code: str) -> str:
    """Puts a legacy partition plan policy code in its canonical LPPP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LPPP-"):
        return clean
    return f"LPPP-{clean.replace(' ', '-')}"


def merge_legacy_partition_plan_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
