"""Scheduled check run plans: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.agreement.expectation_agreement import (
    ExpectationAgreement,
    classify_expectation_agreement,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledCheckRunPlanStatus(StrEnum):
    """Where a scheduled check run plan is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledCheckRunPlan:
    """A scheduled check run plan. Its code is unique within a tenant."""

    code: str
    name: str
    notes: str
    source: str
    window_days: int
    status: ScheduledCheckRunPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCheckRunPlanStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledCheckRunPlanStatus) -> bool:
        match self.status:
            case ScheduledCheckRunPlanStatus.PROPOSED:
                match next_:
                    case ScheduledCheckRunPlanStatus.REJECTED:
                        return True
                return False
            case ScheduledCheckRunPlanStatus.APPROVED:
                return next_ == ScheduledCheckRunPlanStatus.REJECTED
            case ScheduledCheckRunPlanStatus.REJECTED:
                match next_:
                    case ScheduledCheckRunPlanStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledCheckRunPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled check run plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled check run plan'} {self.code}"

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> ScheduledCheckRunPlan:
        return ScheduledCheckRunPlan(
            code=self.code,
            name=self.name,
            notes=self.notes,
            source=self.source,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_scheduled_check_run_plan(code: str, name: str) -> ScheduledCheckRunPlan:
    """Starts a scheduled check run plan in status proposed."""
    return ScheduledCheckRunPlan(
        code=code,
        name=name,
        notes="",
        source="",
        window_days=0,
        status=ScheduledCheckRunPlanStatus.PROPOSED,
    )


class ScheduledCheckRunPlanRule(Protocol):
    """A rule a scheduled check run plan must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledCheckRunPlan) -> list[str]: ...


@dataclass
class ScheduledCheckRunPlanRequiredNameRule:
    message: str

    def check(self, item: ScheduledCheckRunPlan) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCheckRunPlanCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledCheckRunPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledCheckRunPlanNotesLengthRule:
    max_length: int

    def check(self, item: ScheduledCheckRunPlan) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCheckRunPlanValidator:
    """Runs every rule of a scheduled check run plan."""

    rules: list[ScheduledCheckRunPlanRule]

    def validate(self, item: ScheduledCheckRunPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledCheckRunPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledCheckRunPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_check_run_plan_validator() -> ScheduledCheckRunPlanValidator:
    return ScheduledCheckRunPlanValidator(
        rules=[ScheduledCheckRunPlanRequiredNameRule(message="scheduled check run plan needs a value"), ScheduledCheckRunPlanCodePrefixRule(prefix="ACM"), ScheduledCheckRunPlanNotesLengthRule(max_length=32)],
    )


class ScheduledCheckRunPlanStore(Protocol):
    """Keeps scheduled check run plans by code."""

    def find(self, code: str) -> ScheduledCheckRunPlan | None: ...

    def save(self, item: ScheduledCheckRunPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledCheckRunPlan]: ...


@dataclass
class MemoryScheduledCheckRunPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledCheckRunPlan]
    order: list[str]

    def find(self, code: str) -> ScheduledCheckRunPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledCheckRunPlan) -> None:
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

    def list(self) -> list[ScheduledCheckRunPlan]:
        out: list[ScheduledCheckRunPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_check_run_plan_store() -> ScheduledCheckRunPlanStore:
    return MemoryScheduledCheckRunPlanStore(items={}, order=[])


@dataclass
class CachedScheduledCheckRunPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledCheckRunPlanStore
    entries: dict[str, ScheduledCheckRunPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledCheckRunPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledCheckRunPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledCheckRunPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledCheckRunPlan]:
        return self.inner.list()


def new_cached_scheduled_check_run_plan_store(
    inner: MemoryScheduledCheckRunPlanStore,
    ttl: int,
    clock: Clock,
) -> ScheduledCheckRunPlanStore:
    return CachedScheduledCheckRunPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledCheckRunPlanQuery:
    """Selects scheduled check run plans. Empty fields match all."""

    source: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledCheckRunPlan) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledCheckRunPlan]) -> list[ScheduledCheckRunPlan]:
        matched: list[ScheduledCheckRunPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_check_run_plans(
    store: ScheduledCheckRunPlanStore,
    query: ScheduledCheckRunPlanQuery,
) -> list[ScheduledCheckRunPlan]:
    return query.apply(store.list())


@dataclass
class ScheduledCheckRunPlanView:
    """How screens and exports show a scheduled check run plan."""

    code: str
    name_text: str
    notes: str
    source_text: str
    window_days: str
    status_label: str


def to_scheduled_check_run_plan_view(item: ScheduledCheckRunPlan) -> ScheduledCheckRunPlanView:
    return ScheduledCheckRunPlanView(
        code=truncate(item.code, 80),
        name_text=item.name,
        notes=item.notes,
        source_text=item.source,
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_check_run_plan_views(items: list[ScheduledCheckRunPlan]) -> list[ScheduledCheckRunPlanView]:
    views: list[ScheduledCheckRunPlanView] = []
    for item in items:
        views.append(to_scheduled_check_run_plan_view(item))
    return views


def sum_scheduled_check_run_plan_view(view: ScheduledCheckRunPlanView) -> float:
    parsed_window_days = int(view.window_days)
    return float(parsed_window_days)


@dataclass
class ScheduledCheckRunPlanReport:
    """Totals of scheduled check run plans by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_scheduled_check_run_plan_report(
    title: str,
    items: list[ScheduledCheckRunPlan],
    clock: Clock,
) -> ScheduledCheckRunPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledCheckRunPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledCheckRunPlanWorkflow:
    """Moves scheduled check run plans through their life cycle and keeps a journal of what it did."""

    store: ScheduledCheckRunPlanStore
    validator: ScheduledCheckRunPlanValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled check run plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledCheckRunPlanStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled check run plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledCheckRunPlanStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_scheduled_check_run_plan_workflow(
    store: ScheduledCheckRunPlanStore,
    clock: Clock,
) -> ScheduledCheckRunPlanWorkflow:
    return ScheduledCheckRunPlanWorkflow(
        store=store,
        validator=default_scheduled_check_run_plan_validator(),
        clock=clock,
        journal=[],
    )


def normalize_scheduled_check_run_plan_code(code: str) -> str:
    """Puts a scheduled check run plan code in its canonical SCRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCRP-"):
        return clean
    return f"SCRP-{clean.replace(' ', '-')}"


def scheduled_check_run_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85148.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85148.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_scheduled_check_run_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-check-run-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_expectation_agreements_for_plan(items: list[ExpectationAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_scheduled_check_run_plans_from_agreement(
    items: list[ExpectationAgreement],
) -> list[ScheduledCheckRunPlan]:
    out: list[ScheduledCheckRunPlan] = []
    for item in items:
        derived = new_scheduled_check_run_plan(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_scheduled_check_run_plan(item: ScheduledCheckRunPlan) -> str:
    return classify_expectation_agreement(item.measured_value())
