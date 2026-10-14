"""Check run schedules: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CheckRunScheduleStatus(StrEnum):
    """Where a check run schedule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CheckRunSchedule:
    """A check run schedule. Its code is unique within a tenant."""

    code: str
    label: str
    contact_email: str
    revision: int
    drift: float
    column: str
    reviewer: str
    grace_days: int
    ceiling: float
    batch_size: int
    minimum: float
    status: CheckRunScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunScheduleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CheckRunScheduleStatus) -> bool:
        match self.status:
            case CheckRunScheduleStatus.REQUESTED:
                match next_:
                    case CheckRunScheduleStatus.GRANTED | CheckRunScheduleStatus.EXPIRED:
                        return True
                return False
            case CheckRunScheduleStatus.GRANTED:
                return next_ == CheckRunScheduleStatus.REVOKED or next_ == CheckRunScheduleStatus.EXPIRED
            case CheckRunScheduleStatus.REVOKED:
                return next_ == CheckRunScheduleStatus.EXPIRED
        return False

    def move_to(self, next_: CheckRunScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_value(self) -> float:
        return round(float(self.batch_size) + float(self.revision), 2)

    def copy(self) -> CheckRunSchedule:
        return CheckRunSchedule(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            revision=self.revision,
            drift=self.drift,
            column=self.column,
            reviewer=self.reviewer,
            grace_days=self.grace_days,
            ceiling=self.ceiling,
            batch_size=self.batch_size,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_check_run_schedule(code: str, label: str) -> CheckRunSchedule:
    """Starts a check run schedule in status requested."""
    return CheckRunSchedule(
        code=code,
        label=label,
        contact_email="",
        revision=0,
        drift=0.0,
        column="",
        reviewer="",
        grace_days=0,
        ceiling=0.0,
        batch_size=0,
        minimum=0.0,
        status=CheckRunScheduleStatus.REQUESTED,
    )


class CheckRunScheduleRule(Protocol):
    """A rule a check run schedule must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunSchedule) -> list[str]: ...


@dataclass
class CheckRunScheduleCeilingRangeRule:
    min: float
    max: float

    def check(self, item: CheckRunSchedule) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CheckRunScheduleContactEmailLengthRule:
    max_length: int

    def check(self, item: CheckRunSchedule) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunScheduleRevisionRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunSchedule) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class CheckRunScheduleColumnLengthRule:
    max_length: int

    def check(self, item: CheckRunSchedule) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunScheduleRequiredColumnRule:
    message: str

    def check(self, item: CheckRunSchedule) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunScheduleValidator:
    """Runs every rule of a check run schedule."""

    rules: list[CheckRunScheduleRule]

    def validate(self, item: CheckRunSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CheckRunSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_schedule_validator() -> CheckRunScheduleValidator:
    return CheckRunScheduleValidator(
        rules=[CheckRunScheduleCeilingRangeRule(min=2.8, max=4097.3), CheckRunScheduleContactEmailLengthRule(max_length=120), CheckRunScheduleRevisionRangeRule(min=64, max=86400), CheckRunScheduleColumnLengthRule(max_length=86400), CheckRunScheduleRequiredColumnRule(message="check run schedule needs an entry")],
    )


class CheckRunScheduleStore(Protocol):
    """Keeps check run schedules by code."""

    def find(self, code: str) -> CheckRunSchedule | None: ...

    def save(self, item: CheckRunSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunSchedule]: ...


@dataclass
class MemoryCheckRunScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunSchedule]
    order: list[str]

    def find(self, code: str) -> CheckRunSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunSchedule) -> None:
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

    def list(self) -> list[CheckRunSchedule]:
        out: list[CheckRunSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_schedule_store() -> CheckRunScheduleStore:
    return MemoryCheckRunScheduleStore(items={}, order=[])


@dataclass
class CachedCheckRunScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunScheduleStore
    entries: dict[str, CheckRunSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunSchedule]:
        return self.inner.list()


def new_cached_check_run_schedule_store(
    inner: MemoryCheckRunScheduleStore,
    ttl: int,
    clock: Clock,
) -> CheckRunScheduleStore:
    return CachedCheckRunScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunScheduleQuery:
    """Selects check run schedules. Empty fields match all."""

    label: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunSchedule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunSchedule]) -> list[CheckRunSchedule]:
        matched: list[CheckRunSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_schedules(store: CheckRunScheduleStore, query: CheckRunScheduleQuery) -> list[CheckRunSchedule]:
    return query.apply(store.list())


class CheckRunScheduleAdjuster(Protocol):
    """One step of the check run schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunSchedule, value: float) -> float: ...


@dataclass
class CapCheckRunScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CheckRunSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredCheckRunScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CheckRunSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelCheckRunScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CheckRunSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CheckRunScheduleCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: CheckRunSchedule, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class FlaggedCheckRunScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CheckRunSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CheckRunScheduleEngine:
    """Runs the check run schedule steps in order and keeps a trace of each."""

    steps: list[CheckRunScheduleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CheckRunSchedule) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[CheckRunSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_check_run_schedule_engine(flags: Registry) -> CheckRunScheduleEngine:
    return CheckRunScheduleEngine(
        steps=[CapCheckRunScheduleAdjuster(cap=24850.0), TieredCheckRunScheduleAdjuster(bounds=[5840.0, 8966.0], rates=[1.09, 1.02]), LabelCheckRunScheduleAdjuster(factors={"south": 0.76, "central": 0.95}), CheckRunScheduleCeilingOffsetAdjuster(weight=1.03), FlaggedCheckRunScheduleAdjuster(flags=flags, flag="check-run-schedule-batched", percent=9.9)],
        trace=[],
        floor=2.3,
        ceiling=37074.5,
    )


@dataclass
class CheckRunScheduleView:
    """How screens and exports show a check run schedule."""

    code_text: str
    label: str
    contact_email_text: str
    revision_text: str
    drift_text: str
    column_text: str
    reviewer: str
    grace_days: str
    ceiling_text: str
    batch_size: str
    minimum_text: str
    status_label: str


def to_check_run_schedule_view(item: CheckRunSchedule) -> CheckRunScheduleView:
    return CheckRunScheduleView(
        code_text=truncate(item.code, 64),
        label=item.label,
        contact_email_text=item.contact_email,
        revision_text=str(item.revision),
        drift_text=format(item.drift, ".2f"),
        column_text=item.column,
        reviewer=item.reviewer,
        grace_days=str(item.grace_days),
        ceiling_text=format(item.ceiling, ".2f"),
        batch_size=str(item.batch_size),
        minimum_text=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_check_run_schedule_views(items: list[CheckRunSchedule]) -> list[CheckRunScheduleView]:
    views: list[CheckRunScheduleView] = []
    for item in items:
        views.append(to_check_run_schedule_view(item))
    return views


def sum_check_run_schedule_view(view: CheckRunScheduleView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_drift = float(view.drift_text)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_revision) + parsed_drift + float(parsed_grace_days)


@dataclass
class CheckRunScheduleReport:
    """Totals of check run schedules by label."""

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


def build_check_run_schedule_report(
    title: str,
    items: list[CheckRunSchedule],
    clock: Clock,
) -> CheckRunScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return CheckRunScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CheckRunScheduleService:
    """Moves check run schedules through their life cycle and keeps a journal of what it did."""

    store: CheckRunScheduleStore
    validator: CheckRunScheduleValidator
    clock: Clock
    journal: list[str]
    engine: CheckRunScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(CheckRunScheduleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CheckRunScheduleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run schedule {code} not found")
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


def new_check_run_schedule_service(
    store: CheckRunScheduleStore,
    clock: Clock,
    flags: Registry,
) -> CheckRunScheduleService:
    return CheckRunScheduleService(
        store=store,
        validator=default_check_run_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_check_run_schedule_engine(flags),
    )


def merge_check_run_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def check_run_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49133.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49133.0:
            break
        spent += amount
        accepted += 1
    return accepted


def check_run_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.8
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
