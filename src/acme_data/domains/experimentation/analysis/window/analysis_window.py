"""Analysis windows: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AnalysisWindowStatus(StrEnum):
    """Where a analysis window is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AnalysisWindow:
    """One analysis window, with what the planners need to act on it."""

    code: str
    label: str
    sample_rate: float
    job_id: str
    archived: bool
    unit: str
    status: AnalysisWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisWindowStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AnalysisWindowStatus) -> bool:
        match self.status:
            case AnalysisWindowStatus.REQUESTED:
                return next_ == AnalysisWindowStatus.GRANTED
            case AnalysisWindowStatus.GRANTED:
                match next_:
                    case AnalysisWindowStatus.EXPIRED:
                        return True
                return False
            case AnalysisWindowStatus.REVOKED:
                return next_ == AnalysisWindowStatus.EXPIRED
        return False

    def move_to(self, next_: AnalysisWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> AnalysisWindow:
        return AnalysisWindow(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            job_id=self.job_id,
            archived=self.archived,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_analysis_window(code: str, label: str) -> AnalysisWindow:
    """Starts a analysis window in status requested."""
    return AnalysisWindow(
        code=code,
        label=label,
        sample_rate=0.0,
        job_id="",
        archived=False,
        unit="",
        status=AnalysisWindowStatus.REQUESTED,
    )


class AnalysisWindowRule(Protocol):
    """A rule a analysis window must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisWindow) -> list[str]: ...


@dataclass
class AnalysisWindowRequiredLabelRule:
    message: str

    def check(self, item: AnalysisWindow) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisWindowCodePrefixRule:
    prefix: str

    def check(self, item: AnalysisWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AnalysisWindowJobIdLengthRule:
    max_length: int

    def check(self, item: AnalysisWindow) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisWindowLabelLengthRule:
    max_length: int

    def check(self, item: AnalysisWindow) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisWindowAllowedUnitRule:
    allowed: list[str]

    def check(self, item: AnalysisWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is too long"]
        return []


@dataclass
class AnalysisWindowValidator:
    """Runs every rule of a analysis window."""

    rules: list[AnalysisWindowRule]

    def validate(self, item: AnalysisWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AnalysisWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_window_validator() -> AnalysisWindowValidator:
    return AnalysisWindowValidator(
        rules=[AnalysisWindowRequiredLabelRule(message="analysis window needs a value"), AnalysisWindowCodePrefixRule(prefix="REF"), AnalysisWindowJobIdLengthRule(max_length=120), AnalysisWindowLabelLengthRule(max_length=64), AnalysisWindowAllowedUnitRule(allowed=["fallback", "rolling", "batched"])],
    )


class AnalysisWindowStore(Protocol):
    """Keeps analysis windows by code."""

    def find(self, code: str) -> AnalysisWindow | None: ...

    def save(self, item: AnalysisWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisWindow]: ...


@dataclass
class MemoryAnalysisWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisWindow]
    order: list[str]

    def find(self, code: str) -> AnalysisWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisWindow) -> None:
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

    def list(self) -> list[AnalysisWindow]:
        out: list[AnalysisWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_window_store() -> AnalysisWindowStore:
    return MemoryAnalysisWindowStore(items={}, order=[])


@dataclass
class CachedAnalysisWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisWindowStore
    entries: dict[str, AnalysisWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisWindow]:
        return self.inner.list()


def new_cached_analysis_window_store(
    inner: MemoryAnalysisWindowStore,
    ttl: int,
    clock: Clock,
) -> AnalysisWindowStore:
    return CachedAnalysisWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisWindowQuery:
    """Selects analysis windows. Empty fields match all."""

    unit: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisWindow) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisWindow]) -> list[AnalysisWindow]:
        matched: list[AnalysisWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_windows(store: AnalysisWindowStore, query: AnalysisWindowQuery) -> list[AnalysisWindow]:
    return query.apply(store.list())


@dataclass
class AnalysisWindowReport:
    """Totals of analysis windows by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_analysis_window_report(title: str, items: list[AnalysisWindow], clock: Clock) -> AnalysisWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return AnalysisWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AnalysisWindowService:
    """Moves analysis windows through their life cycle and keeps a journal of what it did."""

    store: AnalysisWindowStore
    validator: AnalysisWindowValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis window {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisWindowStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisWindowStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_analysis_window_service(store: AnalysisWindowStore, clock: Clock) -> AnalysisWindowService:
    return AnalysisWindowService(
        store=store,
        validator=default_analysis_window_validator(),
        clock=clock,
        journal=[],
    )


def analysis_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 14478.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 14478.0:
            break
        spent += amount
        accepted += 1
    return accepted


def analysis_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.47
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
