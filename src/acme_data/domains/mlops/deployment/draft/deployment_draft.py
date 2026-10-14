"""Deployment drafts: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DeploymentDraftStatus(StrEnum):
    """Where a deployment draft is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DeploymentDraft:
    """The record of a deployment draft and its current status."""

    code: str
    title: str
    active: bool
    batch_size: int
    notes: str
    model_id: str
    ends_at: int
    minimum: float
    amount: float
    window_days: int
    duration_minutes: int
    status: DeploymentDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentDraftStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DeploymentDraftStatus) -> bool:
        match self.status:
            case DeploymentDraftStatus.CREATED:
                return next_ == DeploymentDraftStatus.VALIDATED or next_ == DeploymentDraftStatus.RETIRED
            case DeploymentDraftStatus.VALIDATED:
                match next_:
                    case DeploymentDraftStatus.PUBLISHED | DeploymentDraftStatus.RETIRED:
                        return True
                return False
            case DeploymentDraftStatus.PUBLISHED:
                match next_:
                    case DeploymentDraftStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'deployment draft'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.ends_at) - float(self.window_days), 2)

    def copy(self) -> DeploymentDraft:
        return DeploymentDraft(
            code=self.code,
            title=self.title,
            active=self.active,
            batch_size=self.batch_size,
            notes=self.notes,
            model_id=self.model_id,
            ends_at=self.ends_at,
            minimum=self.minimum,
            amount=self.amount,
            window_days=self.window_days,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_deployment_draft(code: str, title: str) -> DeploymentDraft:
    """Starts a deployment draft in status created."""
    return DeploymentDraft(
        code=code,
        title=title,
        active=False,
        batch_size=0,
        notes="",
        model_id="",
        ends_at=0,
        minimum=0.0,
        amount=0.0,
        window_days=0,
        duration_minutes=0,
        status=DeploymentDraftStatus.CREATED,
    )


class DeploymentDraftRule(Protocol):
    """A rule a deployment draft must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentDraft) -> list[str]: ...


@dataclass
class DeploymentDraftTitleLengthRule:
    max_length: int

    def check(self, item: DeploymentDraft) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentDraftRequiredNotesRule:
    message: str

    def check(self, item: DeploymentDraft) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentDraftAllowedTitleRule:
    allowed: list[str]

    def check(self, item: DeploymentDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is inconsistent"]
        return []


@dataclass
class DeploymentDraftValidator:
    """Runs every rule of a deployment draft."""

    rules: list[DeploymentDraftRule]

    def validate(self, item: DeploymentDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeploymentDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_draft_validator() -> DeploymentDraftValidator:
    return DeploymentDraftValidator(
        rules=[DeploymentDraftTitleLengthRule(max_length=120), DeploymentDraftRequiredNotesRule(message="deployment draft needs a value"), DeploymentDraftAllowedTitleRule(allowed=[])],
    )


class DeploymentDraftStore(Protocol):
    """Keeps deployment drafts by code."""

    def find(self, code: str) -> DeploymentDraft | None: ...

    def save(self, item: DeploymentDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentDraft]: ...


@dataclass
class MemoryDeploymentDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentDraft]
    order: list[str]

    def find(self, code: str) -> DeploymentDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentDraft) -> None:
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

    def list(self) -> list[DeploymentDraft]:
        out: list[DeploymentDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_draft_store() -> DeploymentDraftStore:
    return MemoryDeploymentDraftStore(items={}, order=[])


@dataclass
class CachedDeploymentDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentDraftStore
    entries: dict[str, DeploymentDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentDraft]:
        return self.inner.list()


def new_cached_deployment_draft_store(
    inner: MemoryDeploymentDraftStore,
    ttl: int,
    clock: Clock,
) -> DeploymentDraftStore:
    return CachedDeploymentDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeploymentDraftQuery:
    """Selects deployment drafts. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentDraft) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentDraft]) -> list[DeploymentDraft]:
        matched: list[DeploymentDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_drafts(store: DeploymentDraftStore, query: DeploymentDraftQuery) -> list[DeploymentDraft]:
    return query.apply(store.list())


class DeploymentDraftAdjuster(Protocol):
    """One step of the deployment draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentDraft, value: float) -> float: ...


@dataclass
class RoundingDeploymentDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedDeploymentDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeploymentDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDeploymentDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleDeploymentDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DeploymentDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredDeploymentDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeploymentDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DeploymentDraftEngine:
    """Runs the deployment draft steps in order and keeps a trace of each."""

    steps: list[DeploymentDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DeploymentDraft) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[DeploymentDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_deployment_draft_engine(flags: Registry) -> DeploymentDraftEngine:
    return DeploymentDraftEngine(
        steps=[RoundingDeploymentDraftAdjuster(step=0.05), FlaggedDeploymentDraftAdjuster(flags=flags, flag="deployment-draft-weighted", percent=-5.1), CapDeploymentDraftAdjuster(cap=48191.0), TitleDeploymentDraftAdjuster(factors={"retail": 0.78}), TieredDeploymentDraftAdjuster(bounds=[5125.0, 6292.0, 8296.0, 9721.0], rates=[0.84, 0.96, 1.02, 0.81])],
        trace=[],
        floor=0.9,
        ceiling=86853.6,
    )


@dataclass
class DeploymentDraftView:
    """How screens and exports show a deployment draft."""

    code_text: str
    title: str
    active: str
    batch_size_text: str
    notes_text: str
    model_id: str
    ends_at_text: str
    minimum: str
    amount_text: str
    window_days: str
    duration_minutes: str
    status_label: str


def to_deployment_draft_view(item: DeploymentDraft) -> DeploymentDraftView:
    return DeploymentDraftView(
        code_text=item.code,
        title=item.title,
        active=f"{item.active}",
        batch_size_text=str(item.batch_size),
        notes_text=truncate(item.notes, 120),
        model_id=item.model_id,
        ends_at_text=str(item.ends_at),
        minimum=format(item.minimum, ".2f"),
        amount_text=format(item.amount, ".2f"),
        window_days=str(item.window_days),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_deployment_draft_views(items: list[DeploymentDraft]) -> list[DeploymentDraftView]:
    views: list[DeploymentDraftView] = []
    for item in items:
        views.append(to_deployment_draft_view(item))
    return views


def sum_deployment_draft_view(view: DeploymentDraftView) -> float:
    parsed_batch_size = int(view.batch_size_text)
    parsed_ends_at = int(view.ends_at_text)
    parsed_minimum = float(view.minimum)
    return float(parsed_batch_size) + float(parsed_ends_at) + parsed_minimum


@dataclass
class DeploymentDraftReport:
    """Totals of deployment drafts by title."""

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


def build_deployment_draft_report(title: str, items: list[DeploymentDraft], clock: Clock) -> DeploymentDraftReport:
    groups: dict[str, list[DeploymentDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DeploymentDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return DeploymentDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DeploymentDraftWorkflow:
    """Moves deployment drafts through their life cycle and keeps a journal of what it did."""

    store: DeploymentDraftStore
    validator: DeploymentDraftValidator
    clock: Clock
    journal: list[str]
    engine: DeploymentDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeploymentDraftStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeploymentDraftStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment draft {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_deployment_draft_workflow(
    store: DeploymentDraftStore,
    clock: Clock,
    flags: Registry,
) -> DeploymentDraftWorkflow:
    return DeploymentDraftWorkflow(
        store=store,
        validator=default_deployment_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_deployment_draft_engine(flags),
    )


def deployment_draft_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def deployment_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12909.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12909.0:
            break
        spent += amount
        accepted += 1
    return accepted


def deployment_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
