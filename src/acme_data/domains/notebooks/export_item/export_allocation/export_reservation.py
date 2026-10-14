"""Export reservations: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.ledger.schedule_mapping import normalize_schedule_mapping_code
from acme_data.domains.notebooks.schedule.ledger.schedule_milestone import ScheduleMilestone
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExportReservationStatus(StrEnum):
    """Where a export reservation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExportReservation:
    """A export reservation. Its code is unique within a tenant."""

    code: str
    title: str
    bytes_scanned: int
    limit: int
    owner_team: str
    contact_email: str
    duration_minutes: int
    owner_id: str
    sample_rate: float
    accuracy: float
    priority: int
    status: ExportReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportReservationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExportReservationStatus) -> bool:
        match self.status:
            case ExportReservationStatus.PROPOSED:
                return next_ == ExportReservationStatus.APPROVED or next_ == ExportReservationStatus.REJECTED
            case ExportReservationStatus.APPROVED:
                return next_ == ExportReservationStatus.REJECTED or next_ == ExportReservationStatus.WITHDRAWN
            case ExportReservationStatus.REJECTED:
                return next_ == ExportReservationStatus.WITHDRAWN
        return False

    def move_to(self, next_: ExportReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'export reservation'} {self.code}"

    def net_volume(self) -> float:
        return round(self.accuracy * float(self.priority), 2)

    def copy(self) -> ExportReservation:
        return ExportReservation(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            limit=self.limit,
            owner_team=self.owner_team,
            contact_email=self.contact_email,
            duration_minutes=self.duration_minutes,
            owner_id=self.owner_id,
            sample_rate=self.sample_rate,
            accuracy=self.accuracy,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_export_reservation(code: str, title: str) -> ExportReservation:
    """Starts a export reservation in status proposed."""
    return ExportReservation(
        code=code,
        title=title,
        bytes_scanned=0,
        limit=0,
        owner_team="",
        contact_email="",
        duration_minutes=0,
        owner_id="",
        sample_rate=0.0,
        accuracy=0.0,
        priority=0,
        status=ExportReservationStatus.PROPOSED,
    )


class ExportReservationRule(Protocol):
    """A rule a export reservation must pass. Check returns its problems, or none."""

    def check(self, item: ExportReservation) -> list[str]: ...


@dataclass
class ExportReservationOwnerTeamLengthRule:
    max_length: int

    def check(self, item: ExportReservation) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportReservationLimitRangeRule:
    min: int
    max: int

    def check(self, item: ExportReservation) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class ExportReservationCodeLengthRule:
    max_length: int

    def check(self, item: ExportReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportReservationValidator:
    """Runs every rule of a export reservation."""

    rules: list[ExportReservationRule]

    def validate(self, item: ExportReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExportReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_reservation_validator() -> ExportReservationValidator:
    return ExportReservationValidator(
        rules=[ExportReservationOwnerTeamLengthRule(max_length=80), ExportReservationLimitRangeRule(min=16, max=86400), ExportReservationCodeLengthRule(max_length=1000)],
    )


class ExportReservationStore(Protocol):
    """Keeps export reservations by code."""

    def find(self, code: str) -> ExportReservation | None: ...

    def save(self, item: ExportReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportReservation]: ...


@dataclass
class MemoryExportReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportReservation]
    order: list[str]

    def find(self, code: str) -> ExportReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportReservation) -> None:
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

    def list(self) -> list[ExportReservation]:
        out: list[ExportReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_reservation_store() -> ExportReservationStore:
    return MemoryExportReservationStore(items={}, order=[])


@dataclass
class CachedExportReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportReservationStore
    entries: dict[str, ExportReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportReservation]:
        return self.inner.list()


def new_cached_export_reservation_store(
    inner: MemoryExportReservationStore,
    ttl: int,
    clock: Clock,
) -> ExportReservationStore:
    return CachedExportReservationStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportReservationQuery:
    """Selects export reservations. Empty fields match all."""

    owner_team: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExportReservation) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportReservation]) -> list[ExportReservation]:
        matched: list[ExportReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_reservations(
    store: ExportReservationStore,
    query: ExportReservationQuery,
) -> list[ExportReservation]:
    return query.apply(store.list())


class ExportReservationStep(Protocol):
    """One step of the export reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportReservation, value: float) -> float: ...


@dataclass
class TieredExportReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExportReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedExportReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExportReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumExportReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExportReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapExportReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExportReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExportReservationEngine:
    """Runs the export reservation steps in order and keeps a trace of each."""

    steps: list[ExportReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExportReservation) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExportReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_export_reservation_engine(flags: Registry) -> ExportReservationEngine:
    return ExportReservationEngine(
        steps=[TieredExportReservationAdjuster(bounds=[2625.0, 5519.0], rates=[0.85, 1.03]), FlaggedExportReservationAdjuster(flags=flags, flag="export-reservation-batched", percent=9.8), MinimumExportReservationAdjuster(minimum=11.2), CapExportReservationAdjuster(cap=26054.0)],
        trace=[],
        floor=0.2,
        ceiling=67701.2,
    )


@dataclass
class ExportReservationView:
    """How screens and exports show a export reservation."""

    code_text: str
    title_text: str
    bytes_scanned: str
    limit: str
    owner_team: str
    contact_email: str
    duration_minutes_text: str
    owner_id: str
    sample_rate: str
    accuracy: str
    priority: str
    status_label: str


def to_export_reservation_view(item: ExportReservation) -> ExportReservationView:
    return ExportReservationView(
        code_text=item.code,
        title_text=truncate(item.title, 80),
        bytes_scanned=str(item.bytes_scanned),
        limit=str(item.limit),
        owner_team=item.owner_team,
        contact_email=item.contact_email,
        duration_minutes_text=str(item.duration_minutes),
        owner_id=truncate(item.owner_id, 40),
        sample_rate=format(item.sample_rate, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_export_reservation_views(items: list[ExportReservation]) -> list[ExportReservationView]:
    views: list[ExportReservationView] = []
    for item in items:
        views.append(to_export_reservation_view(item))
    return views


def sum_export_reservation_view(view: ExportReservationView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_limit = int(view.limit)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return float(parsed_bytes_scanned) + float(parsed_limit) + float(parsed_duration_minutes)


@dataclass
class ExportReservationReport:
    """Totals of export reservations by owner team."""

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


def build_export_reservation_report(
    title: str,
    items: list[ExportReservation],
    clock: Clock,
) -> ExportReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return ExportReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExportReservationCoordinator:
    """Moves export reservations through their life cycle and keeps a journal of what it did."""

    store: ExportReservationStore
    validator: ExportReservationValidator
    clock: Clock
    journal: list[str]
    engine: ExportReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportReservationStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportReservationStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export reservation {code} not found")
        result = self.engine.compute(item)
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


def new_export_reservation_coordinator(
    store: ExportReservationStore,
    clock: Clock,
    flags: Registry,
) -> ExportReservationCoordinator:
    return ExportReservationCoordinator(
        store=store,
        validator=default_export_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_export_reservation_engine(flags),
    )


def export_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 73757.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 73757.0:
            break
        spent += amount
        accepted += 1
    return accepted


def export_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_export_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("export-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_export_reservation_code(code: str) -> str:
    """Puts a export reservation code in its canonical ER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ER-"):
        return clean
    return f"ER-{clean.replace(' ', '-')}"


def summarize_schedule_milestones_for_reservation(items: list[ScheduleMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_export_reservations_from_milestone(items: list[ScheduleMilestone]) -> list[ExportReservation]:
    out: list[ExportReservation] = []
    for item in items:
        derived = new_export_reservation(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def score_export_reservation(item: ExportReservation) -> str:
    return normalize_schedule_mapping_code(item.code)
