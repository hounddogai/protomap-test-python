"""Experiment slots: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.entry.experiment_entry import experiment_entry_bucket
from acme_data.domains.experimentation.experiment.entry.experiment_override import ExperimentOverride
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExperimentSlotStatus(StrEnum):
    """Where a experiment slot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ExperimentSlot:
    """A experiment slot as the experiment team keeps it."""

    code: str
    label: str
    archived: bool
    feature_name: str
    tags: list[str]
    retries: int
    notes: str
    timezone: str
    owner_team: str
    status: ExperimentSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentSlotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ExperimentSlotStatus) -> bool:
        match self.status:
            case ExperimentSlotStatus.OPEN:
                return next_ == ExperimentSlotStatus.RESOLVED
            case ExperimentSlotStatus.IN_REVIEW:
                match next_:
                    case ExperimentSlotStatus.REOPENED:
                        return True
                return False
            case ExperimentSlotStatus.RESOLVED:
                return next_ == ExperimentSlotStatus.REOPENED
            case ExperimentSlotStatus.REOPENED:
                match next_:
                    case ExperimentSlotStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ExperimentSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'experiment slot'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> ExperimentSlot:
        return ExperimentSlot(
            code=self.code,
            label=self.label,
            archived=self.archived,
            feature_name=self.feature_name,
            tags=self.tags,
            retries=self.retries,
            notes=self.notes,
            timezone=self.timezone,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_experiment_slot(code: str, label: str) -> ExperimentSlot:
    """Starts a experiment slot in status open."""
    return ExperimentSlot(
        code=code,
        label=label,
        archived=False,
        feature_name="",
        tags=[],
        retries=0,
        notes="",
        timezone="",
        owner_team="",
        status=ExperimentSlotStatus.OPEN,
    )


class ExperimentSlotRule(Protocol):
    """A rule a experiment slot must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentSlot) -> list[str]: ...


@dataclass
class ExperimentSlotRequiredNotesRule:
    message: str

    def check(self, item: ExperimentSlot) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentSlotRequiredLabelRule:
    message: str

    def check(self, item: ExperimentSlot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentSlotRequiredCodeRule:
    message: str

    def check(self, item: ExperimentSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentSlotCodeLengthRule:
    max_length: int

    def check(self, item: ExperimentSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentSlotAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: ExperimentSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is expired"]
        return []


@dataclass
class ExperimentSlotNotesLengthRule:
    max_length: int

    def check(self, item: ExperimentSlot) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentSlotValidator:
    """Runs every rule of a experiment slot."""

    rules: list[ExperimentSlotRule]

    def validate(self, item: ExperimentSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExperimentSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_slot_validator() -> ExperimentSlotValidator:
    return ExperimentSlotValidator(
        rules=[ExperimentSlotRequiredNotesRule(message="experiment slot needs a value"), ExperimentSlotRequiredLabelRule(message="experiment slot needs an entry"), ExperimentSlotRequiredCodeRule(message="experiment slot needs this field"), ExperimentSlotCodeLengthRule(max_length=1000), ExperimentSlotAllowedTimezoneRule(allowed=["tiered", "manual", "manual"]), ExperimentSlotNotesLengthRule(max_length=16)],
    )


class ExperimentSlotStore(Protocol):
    """Keeps experiment slots by code."""

    def find(self, code: str) -> ExperimentSlot | None: ...

    def save(self, item: ExperimentSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentSlot]: ...


@dataclass
class MemoryExperimentSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentSlot]
    order: list[str]

    def find(self, code: str) -> ExperimentSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentSlot) -> None:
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

    def list(self) -> list[ExperimentSlot]:
        out: list[ExperimentSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_slot_store() -> ExperimentSlotStore:
    return MemoryExperimentSlotStore(items={}, order=[])


@dataclass
class CachedExperimentSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentSlotStore
    entries: dict[str, ExperimentSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentSlot]:
        return self.inner.list()


def new_cached_experiment_slot_store(
    inner: MemoryExperimentSlotStore,
    ttl: int,
    clock: Clock,
) -> ExperimentSlotStore:
    return CachedExperimentSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExperimentSlotQuery:
    """Selects experiment slots. Empty fields match all."""

    owner_team: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentSlot) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentSlot]) -> list[ExperimentSlot]:
        matched: list[ExperimentSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_slots(store: ExperimentSlotStore, query: ExperimentSlotQuery) -> list[ExperimentSlot]:
    return query.apply(store.list())


class ExperimentSlotFactor(Protocol):
    """One step of the experiment slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentSlot, value: float) -> float: ...


@dataclass
class RoundingExperimentSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExperimentSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentExperimentSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExperimentSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamExperimentSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ExperimentSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedExperimentSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExperimentSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExperimentSlotEngine:
    """Runs the experiment slot steps in order and keeps a trace of each."""

    steps: list[ExperimentSlotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExperimentSlot) -> float:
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

    def evaluate_all(self, items: list[ExperimentSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_experiment_slot_engine(flags: Registry) -> ExperimentSlotEngine:
    return ExperimentSlotEngine(
        steps=[RoundingExperimentSlotAdjuster(step=0.1), PercentExperimentSlotAdjuster(percent=-12.6), OwnerTeamExperimentSlotAdjuster(factors={"north": 1.21, "east": 1.18, "south": 1.08}), FlaggedExperimentSlotAdjuster(flags=flags, flag="experiment-slot-manual", percent=-9.5)],
        trace=[],
        floor=4.5,
        ceiling=46663.2,
    )


@dataclass
class ExperimentSlotView:
    """How screens and exports show a experiment slot."""

    code_text: str
    label: str
    archived: str
    feature_name: str
    retries: str
    notes: str
    timezone: str
    owner_team: str
    status_label: str


def to_experiment_slot_view(item: ExperimentSlot) -> ExperimentSlotView:
    return ExperimentSlotView(
        code_text=truncate(item.code, 120),
        label=truncate(item.label, 80),
        archived=f"{item.archived}",
        feature_name=item.feature_name,
        retries=str(item.retries),
        notes=truncate(item.notes, 64),
        timezone=item.timezone,
        owner_team=truncate(item.owner_team, 120),
        status_label=f"{item.status}".upper(),
    )


def to_experiment_slot_views(items: list[ExperimentSlot]) -> list[ExperimentSlotView]:
    views: list[ExperimentSlotView] = []
    for item in items:
        views.append(to_experiment_slot_view(item))
    return views


def sum_experiment_slot_view(view: ExperimentSlotView) -> float:
    parsed_retries = int(view.retries)
    return float(parsed_retries)


@dataclass
class ExperimentSlotReport:
    """Totals of experiment slots by owner team."""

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


def build_experiment_slot_report(title: str, items: list[ExperimentSlot], clock: Clock) -> ExperimentSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ExperimentSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExperimentSlotWorkflow:
    """Moves experiment slots through their life cycle and keeps a journal of what it did."""

    store: ExperimentSlotStore
    validator: ExperimentSlotValidator
    clock: Clock
    journal: list[str]
    engine: ExperimentSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExperimentSlotStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExperimentSlotStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment slot {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_experiment_slot_workflow(
    store: ExperimentSlotStore,
    clock: Clock,
    flags: Registry,
) -> ExperimentSlotWorkflow:
    return ExperimentSlotWorkflow(
        store=store,
        validator=default_experiment_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_experiment_slot_engine(flags),
    )


def experiment_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22373.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22373.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_experiment_slot_code(code: str) -> str:
    """Puts a experiment slot code in its canonical ES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ES-"):
        return clean
    return f"ES-{clean.replace(' ', '-')}"


def summarize_experiment_overrides_for_slot(items: list[ExperimentOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_experiment_slots_from_override(items: list[ExperimentOverride]) -> list[ExperimentSlot]:
    out: list[ExperimentSlot] = []
    for item in items:
        derived = new_experiment_slot(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def merge_experiment_slot(item: ExperimentSlot) -> str:
    return experiment_entry_bucket(item.measured_value())
