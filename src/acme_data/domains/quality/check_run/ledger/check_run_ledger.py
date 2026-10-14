"""Check run ledgers: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CheckRunLedgerStatus(StrEnum):
    """Where a check run ledger is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CheckRunLedger:
    """A check run ledger as the check run team keeps it."""

    code: str
    name: str
    job_id: str
    sequence: int
    archived: bool
    feature_name: str
    status: CheckRunLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunLedgerStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CheckRunLedgerStatus) -> bool:
        match self.status:
            case CheckRunLedgerStatus.PROPOSED:
                match next_:
                    case CheckRunLedgerStatus.APPROVED | CheckRunLedgerStatus.REJECTED:
                        return True
                return False
            case CheckRunLedgerStatus.APPROVED:
                match next_:
                    case CheckRunLedgerStatus.REJECTED | CheckRunLedgerStatus.WITHDRAWN:
                        return True
                return False
            case CheckRunLedgerStatus.REJECTED:
                match next_:
                    case CheckRunLedgerStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CheckRunLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.sequence)

    def copy(self) -> CheckRunLedger:
        return CheckRunLedger(
            code=self.code,
            name=self.name,
            job_id=self.job_id,
            sequence=self.sequence,
            archived=self.archived,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_check_run_ledger(code: str, name: str) -> CheckRunLedger:
    """Starts a check run ledger in status proposed."""
    return CheckRunLedger(
        code=code,
        name=name,
        job_id="",
        sequence=0,
        archived=False,
        feature_name="",
        status=CheckRunLedgerStatus.PROPOSED,
    )


class CheckRunLedgerRule(Protocol):
    """A rule a check run ledger must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunLedger) -> list[str]: ...


@dataclass
class CheckRunLedgerRequiredJobIdRule:
    message: str

    def check(self, item: CheckRunLedger) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunLedgerAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CheckRunLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class CheckRunLedgerSequenceRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunLedger) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CheckRunLedgerArchivedGuardRule:
    limit: int

    def check(self, item: CheckRunLedger) -> list[str]:
        if item.archived and item.sequence > self.limit:
            return [f"sequence {item.sequence} exceeds {self.limit} while archived"]
        return []


@dataclass
class CheckRunLedgerNameLengthRule:
    max_length: int

    def check(self, item: CheckRunLedger) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunLedgerValidator:
    """Runs every rule of a check run ledger."""

    rules: list[CheckRunLedgerRule]

    def validate(self, item: CheckRunLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CheckRunLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_ledger_validator() -> CheckRunLedgerValidator:
    return CheckRunLedgerValidator(
        rules=[CheckRunLedgerRequiredJobIdRule(message="check run ledger needs an entry"), CheckRunLedgerAllowedCodeRule(allowed=["scheduled"]), CheckRunLedgerSequenceRangeRule(min=80, max=86400), CheckRunLedgerArchivedGuardRule(limit=3600), CheckRunLedgerNameLengthRule(max_length=16)],
    )


class CheckRunLedgerStore(Protocol):
    """Keeps check run ledgers by code."""

    def find(self, code: str) -> CheckRunLedger | None: ...

    def save(self, item: CheckRunLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunLedger]: ...


@dataclass
class MemoryCheckRunLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunLedger]
    order: list[str]

    def find(self, code: str) -> CheckRunLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunLedger) -> None:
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

    def list(self) -> list[CheckRunLedger]:
        out: list[CheckRunLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_ledger_store() -> CheckRunLedgerStore:
    return MemoryCheckRunLedgerStore(items={}, order=[])


@dataclass
class CachedCheckRunLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunLedgerStore
    entries: dict[str, CheckRunLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunLedger]:
        return self.inner.list()


def new_cached_check_run_ledger_store(
    inner: MemoryCheckRunLedgerStore,
    ttl: int,
    clock: Clock,
) -> CheckRunLedgerStore:
    return CachedCheckRunLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunLedgerQuery:
    """Selects check run ledgers. Empty fields match all."""

    name: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunLedger) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunLedger]) -> list[CheckRunLedger]:
        matched: list[CheckRunLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_ledgers(store: CheckRunLedgerStore, query: CheckRunLedgerQuery) -> list[CheckRunLedger]:
    return query.apply(store.list())


class CheckRunLedgerStep(Protocol):
    """One step of the check run ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunLedger, value: float) -> float: ...


@dataclass
class NameCheckRunLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CheckRunLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingCheckRunLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CheckRunLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumCheckRunLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CheckRunLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CheckRunLedgerEngine:
    """Runs the check run ledger steps in order and keeps a trace of each."""

    steps: list[CheckRunLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CheckRunLedger) -> float:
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

    def evaluate_all(self, items: list[CheckRunLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_check_run_ledger_engine() -> CheckRunLedgerEngine:
    return CheckRunLedgerEngine(
        steps=[NameCheckRunLedgerAdjuster(factors={"south": 1.33}), RoundingCheckRunLedgerAdjuster(step=5.0), MinimumCheckRunLedgerAdjuster(minimum=19.9)],
        trace=[],
        floor=1.0,
        ceiling=99948.6,
    )


@dataclass
class CheckRunLedgerView:
    """How screens and exports show a check run ledger."""

    code: str
    name: str
    job_id: str
    sequence_text: str
    archived_text: str
    feature_name: str
    status_label: str


def to_check_run_ledger_view(item: CheckRunLedger) -> CheckRunLedgerView:
    return CheckRunLedgerView(
        code=item.code,
        name=item.name,
        job_id=item.job_id,
        sequence_text=str(item.sequence),
        archived_text=f"{item.archived}",
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_check_run_ledger_views(items: list[CheckRunLedger]) -> list[CheckRunLedgerView]:
    views: list[CheckRunLedgerView] = []
    for item in items:
        views.append(to_check_run_ledger_view(item))
    return views


def sum_check_run_ledger_view(view: CheckRunLedgerView) -> float:
    parsed_sequence = int(view.sequence_text)
    return float(parsed_sequence)


@dataclass
class CheckRunLedgerReport:
    """Totals of check run ledgers by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_check_run_ledger_report(title: str, items: list[CheckRunLedger], clock: Clock) -> CheckRunLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return CheckRunLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CheckRunLedgerWorkflow:
    """Moves check run ledgers through their life cycle and keeps a journal of what it did."""

    store: CheckRunLedgerStore
    validator: CheckRunLedgerValidator
    clock: Clock
    journal: list[str]
    engine: CheckRunLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(CheckRunLedgerStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CheckRunLedgerStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run ledger {code} not found")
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


def new_check_run_ledger_workflow(store: CheckRunLedgerStore, clock: Clock) -> CheckRunLedgerWorkflow:
    return CheckRunLedgerWorkflow(
        store=store,
        validator=default_check_run_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_check_run_ledger_engine(),
    )


def classify_check_run_ledger(score: float) -> str:
    """Names the band a check run ledger score falls in."""
    if score < 19.7:
        return "minimal"
    if score < 27.4:
        return "watch"
    if score < 48.3:
        return "critical"
    if score < 89.3:
        return "medium"
    return "elevated"


def normalize_check_run_ledger_code(code: str) -> str:
    """Puts a check run ledger code in its canonical CRL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRL-"):
        return clean
    return f"CRL-{clean.replace(' ', '-')}"


def check_run_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
