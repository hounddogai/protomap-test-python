"""Export policies: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.parameter_target.fallback_parameter_rule import (
    FallbackParameterRule,
    normalize_fallback_parameter_rule_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExportPolicyStatus(StrEnum):
    """Where a export policy is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ExportPolicy:
    """One export policy, with what the planners need to act on it."""

    code: str
    label: str
    column: str
    owner_id: str
    external_ref: str
    floor_value: float
    summary: str
    status: ExportPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportPolicyStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ExportPolicyStatus) -> bool:
        match self.status:
            case ExportPolicyStatus.CREATED:
                return next_ == ExportPolicyStatus.VALIDATED
            case ExportPolicyStatus.VALIDATED:
                match next_:
                    case ExportPolicyStatus.PUBLISHED:
                        return True
                return False
            case ExportPolicyStatus.PUBLISHED:
                match next_:
                    case ExportPolicyStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ExportPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return self.floor_value

    def copy(self) -> ExportPolicy:
        return ExportPolicy(
            code=self.code,
            label=self.label,
            column=self.column,
            owner_id=self.owner_id,
            external_ref=self.external_ref,
            floor_value=self.floor_value,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_export_policy(code: str, label: str) -> ExportPolicy:
    """Starts a export policy in status created."""
    return ExportPolicy(
        code=code,
        label=label,
        column="",
        owner_id="",
        external_ref="",
        floor_value=0.0,
        summary="",
        status=ExportPolicyStatus.CREATED,
    )


class ExportPolicyRule(Protocol):
    """A rule a export policy must pass. Check returns its problems, or none."""

    def check(self, item: ExportPolicy) -> list[str]: ...


@dataclass
class ExportPolicyLabelLengthRule:
    max_length: int

    def check(self, item: ExportPolicy) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportPolicyAllowedColumnRule:
    allowed: list[str]

    def check(self, item: ExportPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is above maximum"]
        return []


@dataclass
class ExportPolicyColumnLengthRule:
    max_length: int

    def check(self, item: ExportPolicy) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportPolicyValidator:
    """Runs every rule of a export policy."""

    rules: list[ExportPolicyRule]

    def validate(self, item: ExportPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExportPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_policy_validator() -> ExportPolicyValidator:
    return ExportPolicyValidator(
        rules=[ExportPolicyLabelLengthRule(max_length=16), ExportPolicyAllowedColumnRule(allowed=["scheduled", "strict", "default"]), ExportPolicyColumnLengthRule(max_length=86400)],
    )


class ExportPolicyStore(Protocol):
    """Keeps export policies by code."""

    def find(self, code: str) -> ExportPolicy | None: ...

    def save(self, item: ExportPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportPolicy]: ...


@dataclass
class MemoryExportPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportPolicy]
    order: list[str]

    def find(self, code: str) -> ExportPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportPolicy) -> None:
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

    def list(self) -> list[ExportPolicy]:
        out: list[ExportPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_policy_store() -> ExportPolicyStore:
    return MemoryExportPolicyStore(items={}, order=[])


@dataclass
class CachedExportPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportPolicyStore
    entries: dict[str, ExportPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportPolicy]:
        return self.inner.list()


def new_cached_export_policy_store(inner: MemoryExportPolicyStore, ttl: int, clock: Clock) -> ExportPolicyStore:
    return CachedExportPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportPolicyQuery:
    """Selects export policies. Empty fields match all."""

    label: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExportPolicy) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportPolicy]) -> list[ExportPolicy]:
        matched: list[ExportPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_policies(store: ExportPolicyStore, query: ExportPolicyQuery) -> list[ExportPolicy]:
    return query.apply(store.list())


class ExportPolicyModifier(Protocol):
    """One step of the export policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportPolicy, value: float) -> float: ...


@dataclass
class MinimumExportPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExportPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelExportPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ExportPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedExportPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExportPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentExportPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExportPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExportPolicyEngine:
    """Runs the export policy steps in order and keeps a trace of each."""

    steps: list[ExportPolicyModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExportPolicy) -> float:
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

    def evaluate_all(self, items: list[ExportPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_export_policy_engine(flags: Registry) -> ExportPolicyEngine:
    return ExportPolicyEngine(
        steps=[MinimumExportPolicyAdjuster(minimum=47.8), LabelExportPolicyAdjuster(factors={"retail": 0.73, "north": 0.71}), FlaggedExportPolicyAdjuster(flags=flags, flag="export-policy-capped", percent=5.8), PercentExportPolicyAdjuster(percent=16.0)],
        trace=[],
        floor=4.6,
        ceiling=40072.1,
    )


@dataclass
class ExportPolicyView:
    """How screens and exports show a export policy."""

    code_text: str
    label: str
    column: str
    owner_id: str
    external_ref_text: str
    floor_value: str
    summary_text: str
    status_label: str


def to_export_policy_view(item: ExportPolicy) -> ExportPolicyView:
    return ExportPolicyView(
        code_text=item.code,
        label=item.label,
        column=truncate(item.column, 40),
        owner_id=truncate(item.owner_id, 120),
        external_ref_text=item.external_ref,
        floor_value=format(item.floor_value, ".2f"),
        summary_text=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_export_policy_views(items: list[ExportPolicy]) -> list[ExportPolicyView]:
    views: list[ExportPolicyView] = []
    for item in items:
        views.append(to_export_policy_view(item))
    return views


def sum_export_policy_view(view: ExportPolicyView) -> float:
    parsed_floor_value = float(view.floor_value)
    return parsed_floor_value


@dataclass
class ExportPolicyReport:
    """Totals of export policies by label."""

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


def build_export_policy_report(title: str, items: list[ExportPolicy], clock: Clock) -> ExportPolicyReport:
    groups: dict[str, list[ExportPolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExportPolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ExportPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def export_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def export_policy_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_export_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("export-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_export_policy(score: float) -> str:
    """Names the band a export policy score falls in."""
    if score < 3.3:
        return "watch"
    if score < 23.0:
        return "ok"
    if score < 82.1:
        return "low"
    return "critical"


def summarize_fallback_parameter_rules_for_policy(items: list[FallbackParameterRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_export_policies_from_rule(items: list[FallbackParameterRule]) -> list[ExportPolicy]:
    out: list[ExportPolicy] = []
    for item in items:
        derived = new_export_policy(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def classify_export_policy_extra(item: ExportPolicy) -> str:
    return normalize_fallback_parameter_rule_code(item.code)
