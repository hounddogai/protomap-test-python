"""Manual join path audits: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.rule.query_plan_agreement import classify_query_plan_agreement
from acme_data.domains.semantic.query_plan.rule.query_plan_rule import QueryPlanRule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualJoinPathAuditStatus(StrEnum):
    """Where a manual join path audit is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualJoinPathAudit:
    """A manual join path audit as the join path team keeps it."""

    code: str
    title: str
    ceiling: float
    external_ref: str
    floor_value: float
    schema_version: int
    timezone: str
    partition: str
    revision: int
    owner_id: str
    status: ManualJoinPathAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualJoinPathAuditStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualJoinPathAuditStatus) -> bool:
        match self.status:
            case ManualJoinPathAuditStatus.PROPOSED:
                match next_:
                    case ManualJoinPathAuditStatus.APPROVED:
                        return True
                return False
            case ManualJoinPathAuditStatus.APPROVED:
                return next_ == ManualJoinPathAuditStatus.REJECTED
            case ManualJoinPathAuditStatus.REJECTED:
                match next_:
                    case ManualJoinPathAuditStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ManualJoinPathAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual join path audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'manual join path audit'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.revision) + self.floor_value, 2)

    def copy(self) -> ManualJoinPathAudit:
        return ManualJoinPathAudit(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            external_ref=self.external_ref,
            floor_value=self.floor_value,
            schema_version=self.schema_version,
            timezone=self.timezone,
            partition=self.partition,
            revision=self.revision,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_join_path_audit(code: str, title: str) -> ManualJoinPathAudit:
    """Starts a manual join path audit in status proposed."""
    return ManualJoinPathAudit(
        code=code,
        title=title,
        ceiling=0.0,
        external_ref="",
        floor_value=0.0,
        schema_version=0,
        timezone="",
        partition="",
        revision=0,
        owner_id="",
        status=ManualJoinPathAuditStatus.PROPOSED,
    )


class ManualJoinPathAuditRule(Protocol):
    """A rule a manual join path audit must pass. Check returns its problems, or none."""

    def check(self, item: ManualJoinPathAudit) -> list[str]: ...


@dataclass
class ManualJoinPathAuditAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualJoinPathAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class ManualJoinPathAuditCodePrefixRule:
    prefix: str

    def check(self, item: ManualJoinPathAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualJoinPathAuditRequiredCodeRule:
    message: str

    def check(self, item: ManualJoinPathAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualJoinPathAuditCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ManualJoinPathAudit) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualJoinPathAuditRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ManualJoinPathAudit) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class ManualJoinPathAuditValidator:
    """Runs every rule of a manual join path audit."""

    rules: list[ManualJoinPathAuditRule]

    def validate(self, item: ManualJoinPathAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualJoinPathAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualJoinPathAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_join_path_audit_validator() -> ManualJoinPathAuditValidator:
    return ManualJoinPathAuditValidator(
        rules=[ManualJoinPathAuditAllowedCodeRule(allowed=[]), ManualJoinPathAuditCodePrefixRule(prefix="Q"), ManualJoinPathAuditRequiredCodeRule(message="manual join path audit needs a value"), ManualJoinPathAuditCeilingRangeRule(min=2.7, max=1865.7), ManualJoinPathAuditRevisionRangeRule(min=255, max=1000)],
    )


class ManualJoinPathAuditStore(Protocol):
    """Keeps manual join path audits by code."""

    def find(self, code: str) -> ManualJoinPathAudit | None: ...

    def save(self, item: ManualJoinPathAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualJoinPathAudit]: ...


@dataclass
class MemoryManualJoinPathAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualJoinPathAudit]
    order: list[str]

    def find(self, code: str) -> ManualJoinPathAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualJoinPathAudit) -> None:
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

    def list(self) -> list[ManualJoinPathAudit]:
        out: list[ManualJoinPathAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_join_path_audit_store() -> ManualJoinPathAuditStore:
    return MemoryManualJoinPathAuditStore(items={}, order=[])


@dataclass
class CachedManualJoinPathAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualJoinPathAuditStore
    entries: dict[str, ManualJoinPathAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualJoinPathAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualJoinPathAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualJoinPathAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualJoinPathAudit]:
        return self.inner.list()


def new_cached_manual_join_path_audit_store(
    inner: MemoryManualJoinPathAuditStore,
    ttl: int,
    clock: Clock,
) -> ManualJoinPathAuditStore:
    return CachedManualJoinPathAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualJoinPathAuditQuery:
    """Selects manual join path audits. Empty fields match all."""

    title: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualJoinPathAudit) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualJoinPathAudit]) -> list[ManualJoinPathAudit]:
        matched: list[ManualJoinPathAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_join_path_audits(
    store: ManualJoinPathAuditStore,
    query: ManualJoinPathAuditQuery,
) -> list[ManualJoinPathAudit]:
    return query.apply(store.list())


class ManualJoinPathAuditFactor(Protocol):
    """One step of the manual join path audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualJoinPathAudit, value: float) -> float: ...


@dataclass
class MinimumManualJoinPathAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualJoinPathAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredManualJoinPathAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualJoinPathAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentManualJoinPathAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualJoinPathAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingManualJoinPathAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualJoinPathAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualJoinPathAuditEngine:
    """Runs the manual join path audit steps in order and keeps a trace of each."""

    steps: list[ManualJoinPathAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualJoinPathAudit) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualJoinPathAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_join_path_audit_engine() -> ManualJoinPathAuditEngine:
    return ManualJoinPathAuditEngine(
        steps=[MinimumManualJoinPathAuditAdjuster(minimum=35.8), TieredManualJoinPathAuditAdjuster(bounds=[3398.0, 4732.0, 5833.0, 7761.0], rates=[0.83, 0.98, 0.96, 0.89]), PercentManualJoinPathAuditAdjuster(percent=5.0), RoundingManualJoinPathAuditAdjuster(step=5.0)],
        trace=[],
        floor=4.7,
        ceiling=84690.3,
    )


@dataclass
class ManualJoinPathAuditView:
    """How screens and exports show a manual join path audit."""

    code: str
    title_text: str
    ceiling: str
    external_ref: str
    floor_value_text: str
    schema_version: str
    timezone: str
    partition_text: str
    revision: str
    owner_id: str
    status_label: str


def to_manual_join_path_audit_view(item: ManualJoinPathAudit) -> ManualJoinPathAuditView:
    return ManualJoinPathAuditView(
        code=item.code,
        title_text=item.title,
        ceiling=format(item.ceiling, ".2f"),
        external_ref=truncate(item.external_ref, 80),
        floor_value_text=format(item.floor_value, ".2f"),
        schema_version=str(item.schema_version),
        timezone=item.timezone,
        partition_text=item.partition,
        revision=str(item.revision),
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_manual_join_path_audit_views(items: list[ManualJoinPathAudit]) -> list[ManualJoinPathAuditView]:
    views: list[ManualJoinPathAuditView] = []
    for item in items:
        views.append(to_manual_join_path_audit_view(item))
    return views


def sum_manual_join_path_audit_view(view: ManualJoinPathAuditView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_floor_value = float(view.floor_value_text)
    parsed_schema_version = int(view.schema_version)
    return parsed_ceiling + parsed_floor_value + float(parsed_schema_version)


@dataclass
class ManualJoinPathAuditReport:
    """Totals of manual join path audits by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_manual_join_path_audit_report(
    title: str,
    items: list[ManualJoinPathAudit],
    clock: Clock,
) -> ManualJoinPathAuditReport:
    groups: dict[str, list[ManualJoinPathAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualJoinPathAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return ManualJoinPathAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualJoinPathAuditWorkflow:
    """Moves manual join path audits through their life cycle and keeps a journal of what it did."""

    store: ManualJoinPathAuditStore
    validator: ManualJoinPathAuditValidator
    clock: Clock
    journal: list[str]
    engine: ManualJoinPathAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual join path audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualJoinPathAuditStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual join path audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualJoinPathAuditStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual join path audit {code} not found")
        result = self.engine.evaluate(item)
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


def new_manual_join_path_audit_workflow(
    store: ManualJoinPathAuditStore,
    clock: Clock,
) -> ManualJoinPathAuditWorkflow:
    return ManualJoinPathAuditWorkflow(
        store=store,
        validator=default_manual_join_path_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_join_path_audit_engine(),
    )


def manual_join_path_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_join_path_audit_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_query_plan_rules_for_audit(items: list[QueryPlanRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_manual_join_path_audits_from_rule(items: list[QueryPlanRule]) -> list[ManualJoinPathAudit]:
    out: list[ManualJoinPathAudit] = []
    for item in items:
        derived = new_manual_join_path_audit(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_manual_join_path_audit(item: ManualJoinPathAudit) -> str:
    return classify_query_plan_agreement(item.weighted_total())
