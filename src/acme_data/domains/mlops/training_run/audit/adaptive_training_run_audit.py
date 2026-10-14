"""Adaptive training run audits: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveTrainingRunAuditStatus(StrEnum):
    """Where a adaptive training run audit is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveTrainingRunAudit:
    """A adaptive training run audit. Its code is unique within a tenant."""

    code: str
    title: str
    feature_name: str
    window_days: int
    ceiling: float
    sequence: int
    freshness_hours: int
    rate: float
    budget: float
    owner_id: str
    attributes: dict[str, str]
    status: AdaptiveTrainingRunAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveTrainingRunAuditStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveTrainingRunAuditStatus) -> bool:
        match self.status:
            case AdaptiveTrainingRunAuditStatus.PROPOSED:
                match next_:
                    case AdaptiveTrainingRunAuditStatus.REJECTED | AdaptiveTrainingRunAuditStatus.WITHDRAWN:
                        return True
                return False
            case AdaptiveTrainingRunAuditStatus.APPROVED:
                match next_:
                    case AdaptiveTrainingRunAuditStatus.REJECTED | AdaptiveTrainingRunAuditStatus.WITHDRAWN:
                        return True
                return False
            case AdaptiveTrainingRunAuditStatus.REJECTED:
                match next_:
                    case AdaptiveTrainingRunAuditStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveTrainingRunAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive training run audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive training run audit'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_value(self) -> float:
        return round(float(self.freshness_hours) * self.ceiling, 2)

    def copy(self) -> AdaptiveTrainingRunAudit:
        return AdaptiveTrainingRunAudit(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            window_days=self.window_days,
            ceiling=self.ceiling,
            sequence=self.sequence,
            freshness_hours=self.freshness_hours,
            rate=self.rate,
            budget=self.budget,
            owner_id=self.owner_id,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_training_run_audit(code: str, title: str) -> AdaptiveTrainingRunAudit:
    """Starts a adaptive training run audit in status proposed."""
    return AdaptiveTrainingRunAudit(
        code=code,
        title=title,
        feature_name="",
        window_days=0,
        ceiling=0.0,
        sequence=0,
        freshness_hours=0,
        rate=0.0,
        budget=0.0,
        owner_id="",
        attributes={},
        status=AdaptiveTrainingRunAuditStatus.PROPOSED,
    )


class AdaptiveTrainingRunAuditRule(Protocol):
    """A rule a adaptive training run audit must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveTrainingRunAudit) -> list[str]: ...


@dataclass
class AdaptiveTrainingRunAuditWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveTrainingRunAudit) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveTrainingRunAuditTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveTrainingRunAudit) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveTrainingRunAuditRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveTrainingRunAudit) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveTrainingRunAuditValidator:
    """Runs every rule of a adaptive training run audit."""

    rules: list[AdaptiveTrainingRunAuditRule]

    def validate(self, item: AdaptiveTrainingRunAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveTrainingRunAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveTrainingRunAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_training_run_audit_validator() -> AdaptiveTrainingRunAuditValidator:
    return AdaptiveTrainingRunAuditValidator(
        rules=[AdaptiveTrainingRunAuditWindowDaysRangeRule(min=120, max=86400), AdaptiveTrainingRunAuditTitleLengthRule(max_length=3600), AdaptiveTrainingRunAuditRequiredTitleRule(message="adaptive training run audit needs this field")],
    )


class AdaptiveTrainingRunAuditStore(Protocol):
    """Keeps adaptive training run audits by code."""

    def find(self, code: str) -> AdaptiveTrainingRunAudit | None: ...

    def save(self, item: AdaptiveTrainingRunAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveTrainingRunAudit]: ...


@dataclass
class MemoryAdaptiveTrainingRunAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveTrainingRunAudit]
    order: list[str]

    def find(self, code: str) -> AdaptiveTrainingRunAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveTrainingRunAudit) -> None:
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

    def list(self) -> list[AdaptiveTrainingRunAudit]:
        out: list[AdaptiveTrainingRunAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_training_run_audit_store() -> AdaptiveTrainingRunAuditStore:
    return MemoryAdaptiveTrainingRunAuditStore(items={}, order=[])


@dataclass
class CachedAdaptiveTrainingRunAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveTrainingRunAuditStore
    entries: dict[str, AdaptiveTrainingRunAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveTrainingRunAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveTrainingRunAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveTrainingRunAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveTrainingRunAudit]:
        return self.inner.list()


def new_cached_adaptive_training_run_audit_store(
    inner: MemoryAdaptiveTrainingRunAuditStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveTrainingRunAuditStore:
    return CachedAdaptiveTrainingRunAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveTrainingRunAuditQuery:
    """Selects adaptive training run audits. Empty fields match all."""

    title: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveTrainingRunAudit) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveTrainingRunAudit]) -> list[AdaptiveTrainingRunAudit]:
        matched: list[AdaptiveTrainingRunAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_training_run_audits(
    store: AdaptiveTrainingRunAuditStore,
    query: AdaptiveTrainingRunAuditQuery,
) -> list[AdaptiveTrainingRunAudit]:
    return query.apply(store.list())


class AdaptiveTrainingRunAuditFactor(Protocol):
    """One step of the adaptive training run audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveTrainingRunAudit, value: float) -> float: ...


@dataclass
class TitleAdaptiveTrainingRunAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: AdaptiveTrainingRunAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingAdaptiveTrainingRunAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveTrainingRunAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentAdaptiveTrainingRunAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveTrainingRunAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveTrainingRunAuditEngine:
    """Runs the adaptive training run audit steps in order and keeps a trace of each."""

    steps: list[AdaptiveTrainingRunAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveTrainingRunAudit) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveTrainingRunAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_training_run_audit_engine() -> AdaptiveTrainingRunAuditEngine:
    return AdaptiveTrainingRunAuditEngine(
        steps=[TitleAdaptiveTrainingRunAuditAdjuster(factors={"north": 0.95, "online": 1.19}), RoundingAdaptiveTrainingRunAuditAdjuster(step=0.5), PercentAdaptiveTrainingRunAuditAdjuster(percent=24.8)],
        trace=[],
        floor=3.3,
        ceiling=10188.8,
    )


@dataclass
class AdaptiveTrainingRunAuditView:
    """How screens and exports show a adaptive training run audit."""

    code: str
    title: str
    feature_name_text: str
    window_days: str
    ceiling: str
    sequence: str
    freshness_hours: str
    rate_text: str
    budget_text: str
    owner_id: str
    status_label: str


def to_adaptive_training_run_audit_view(item: AdaptiveTrainingRunAudit) -> AdaptiveTrainingRunAuditView:
    return AdaptiveTrainingRunAuditView(
        code=item.code,
        title=item.title,
        feature_name_text=item.feature_name,
        window_days=str(item.window_days),
        ceiling=format(item.ceiling, ".2f"),
        sequence=str(item.sequence),
        freshness_hours=str(item.freshness_hours),
        rate_text=format(item.rate, ".2f"),
        budget_text=format(item.budget, ".2f"),
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_training_run_audit_views(
    items: list[AdaptiveTrainingRunAudit],
) -> list[AdaptiveTrainingRunAuditView]:
    views: list[AdaptiveTrainingRunAuditView] = []
    for item in items:
        views.append(to_adaptive_training_run_audit_view(item))
    return views


def sum_adaptive_training_run_audit_view(view: AdaptiveTrainingRunAuditView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_ceiling = float(view.ceiling)
    parsed_sequence = int(view.sequence)
    return float(parsed_window_days) + parsed_ceiling + float(parsed_sequence)


@dataclass
class AdaptiveTrainingRunAuditReport:
    """Totals of adaptive training run audits by title."""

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


def build_adaptive_training_run_audit_report(
    title: str,
    items: list[AdaptiveTrainingRunAudit],
    clock: Clock,
) -> AdaptiveTrainingRunAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveTrainingRunAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveTrainingRunAuditDesk:
    """Moves adaptive training run audits through their life cycle and keeps a journal of what it did."""

    store: AdaptiveTrainingRunAuditStore
    validator: AdaptiveTrainingRunAuditValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveTrainingRunAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive training run audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveTrainingRunAuditStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive training run audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveTrainingRunAuditStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive training run audit {code} not found")
        result = self.engine.evaluate(item)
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


def new_adaptive_training_run_audit_desk(
    store: AdaptiveTrainingRunAuditStore,
    clock: Clock,
) -> AdaptiveTrainingRunAuditDesk:
    return AdaptiveTrainingRunAuditDesk(
        store=store,
        validator=default_adaptive_training_run_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_training_run_audit_engine(),
    )


def adaptive_training_run_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def probe_adaptive_training_run_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-training-run-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
