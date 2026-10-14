"""Experiment notices: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExperimentNoticeStatus(StrEnum):
    """Where a experiment notice is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ExperimentNotice:
    """One experiment notice, with what the planners need to act on it."""

    code: str
    title: str
    description: str
    locale: str
    priority: int
    amount: float
    bytes_scanned: int
    partition: str
    status: ExperimentNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentNoticeStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ExperimentNoticeStatus) -> bool:
        match self.status:
            case ExperimentNoticeStatus.DRAFT:
                return next_ == ExperimentNoticeStatus.PENDING or next_ == ExperimentNoticeStatus.ACTIVE
            case ExperimentNoticeStatus.PENDING:
                return next_ == ExperimentNoticeStatus.ACTIVE or next_ == ExperimentNoticeStatus.SUSPENDED
            case ExperimentNoticeStatus.ACTIVE:
                match next_:
                    case ExperimentNoticeStatus.SUSPENDED | ExperimentNoticeStatus.CLOSED:
                        return True
                return False
            case ExperimentNoticeStatus.SUSPENDED:
                match next_:
                    case ExperimentNoticeStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ExperimentNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_exposure(self) -> float:
        return round(float(self.priority) - float(self.bytes_scanned), 2)

    def copy(self) -> ExperimentNotice:
        return ExperimentNotice(
            code=self.code,
            title=self.title,
            description=self.description,
            locale=self.locale,
            priority=self.priority,
            amount=self.amount,
            bytes_scanned=self.bytes_scanned,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_experiment_notice(code: str, title: str) -> ExperimentNotice:
    """Starts a experiment notice in status draft."""
    return ExperimentNotice(
        code=code,
        title=title,
        description="",
        locale="",
        priority=0,
        amount=0.0,
        bytes_scanned=0,
        partition="",
        status=ExperimentNoticeStatus.DRAFT,
    )


class ExperimentNoticeRule(Protocol):
    """A rule a experiment notice must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentNotice) -> list[str]: ...


@dataclass
class ExperimentNoticeDescriptionLengthRule:
    max_length: int

    def check(self, item: ExperimentNotice) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentNoticeAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: ExperimentNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is duplicated"]
        return []


@dataclass
class ExperimentNoticeTitleLengthRule:
    max_length: int

    def check(self, item: ExperimentNotice) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentNoticeRequiredLocaleRule:
    message: str

    def check(self, item: ExperimentNotice) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentNoticeLocaleLengthRule:
    max_length: int

    def check(self, item: ExperimentNotice) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentNoticeRequiredCodeRule:
    message: str

    def check(self, item: ExperimentNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentNoticeValidator:
    """Runs every rule of a experiment notice."""

    rules: list[ExperimentNoticeRule]

    def validate(self, item: ExperimentNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExperimentNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_notice_validator() -> ExperimentNoticeValidator:
    return ExperimentNoticeValidator(
        rules=[ExperimentNoticeDescriptionLengthRule(max_length=255), ExperimentNoticeAllowedDescriptionRule(allowed=["primary", "rolling"]), ExperimentNoticeTitleLengthRule(max_length=86400), ExperimentNoticeRequiredLocaleRule(message="experiment notice needs this field"), ExperimentNoticeLocaleLengthRule(max_length=255), ExperimentNoticeRequiredCodeRule(message="experiment notice needs this field")],
    )


class ExperimentNoticeStore(Protocol):
    """Keeps experiment notices by code."""

    def find(self, code: str) -> ExperimentNotice | None: ...

    def save(self, item: ExperimentNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentNotice]: ...


@dataclass
class MemoryExperimentNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentNotice]
    order: list[str]

    def find(self, code: str) -> ExperimentNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentNotice) -> None:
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

    def list(self) -> list[ExperimentNotice]:
        out: list[ExperimentNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_notice_store() -> ExperimentNoticeStore:
    return MemoryExperimentNoticeStore(items={}, order=[])


@dataclass
class CachedExperimentNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentNoticeStore
    entries: dict[str, ExperimentNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentNotice]:
        return self.inner.list()


def new_cached_experiment_notice_store(
    inner: MemoryExperimentNoticeStore,
    ttl: int,
    clock: Clock,
) -> ExperimentNoticeStore:
    return CachedExperimentNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExperimentNoticeQuery:
    """Selects experiment notices. Empty fields match all."""

    locale: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentNotice) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentNotice]) -> list[ExperimentNotice]:
        matched: list[ExperimentNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_notices(store: ExperimentNoticeStore, query: ExperimentNoticeQuery) -> list[ExperimentNotice]:
    return query.apply(store.list())


class ExperimentNoticeAdjuster(Protocol):
    """One step of the experiment notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentNotice, value: float) -> float: ...


@dataclass
class CapExperimentNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExperimentNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedExperimentNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExperimentNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingExperimentNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExperimentNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumExperimentNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExperimentNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ExperimentNoticeEngine:
    """Runs the experiment notice steps in order and keeps a trace of each."""

    steps: list[ExperimentNoticeAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExperimentNotice) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExperimentNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_experiment_notice_engine(flags: Registry) -> ExperimentNoticeEngine:
    return ExperimentNoticeEngine(
        steps=[CapExperimentNoticeAdjuster(cap=43431.0), FlaggedExperimentNoticeAdjuster(flags=flags, flag="experiment-notice-seasonal", percent=8.0), RoundingExperimentNoticeAdjuster(step=0.05), MinimumExperimentNoticeAdjuster(minimum=19.8)],
        trace=[],
        floor=3.3,
        ceiling=83349.7,
    )


@dataclass
class ExperimentNoticeView:
    """How screens and exports show a experiment notice."""

    code: str
    title_text: str
    description_text: str
    locale_text: str
    priority: str
    amount_text: str
    bytes_scanned: str
    partition: str
    status_label: str


def to_experiment_notice_view(item: ExperimentNotice) -> ExperimentNoticeView:
    return ExperimentNoticeView(
        code=item.code,
        title_text=item.title,
        description_text=item.description,
        locale_text=item.locale,
        priority=str(item.priority),
        amount_text=format(item.amount, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_experiment_notice_views(items: list[ExperimentNotice]) -> list[ExperimentNoticeView]:
    views: list[ExperimentNoticeView] = []
    for item in items:
        views.append(to_experiment_notice_view(item))
    return views


def sum_experiment_notice_view(view: ExperimentNoticeView) -> float:
    parsed_priority = int(view.priority)
    parsed_amount = float(view.amount_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_priority) + parsed_amount + float(parsed_bytes_scanned)


@dataclass
class ExperimentNoticeReport:
    """Totals of experiment notices by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_experiment_notice_report(
    title: str,
    items: list[ExperimentNotice],
    clock: Clock,
) -> ExperimentNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ExperimentNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExperimentNoticeService:
    """Moves experiment notices through their life cycle and keeps a journal of what it did."""

    store: ExperimentNoticeStore
    validator: ExperimentNoticeValidator
    clock: Clock
    journal: list[str]
    engine: ExperimentNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExperimentNoticeStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExperimentNoticeStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment notice {code} not found")
        result = self.engine.price(item)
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


def new_experiment_notice_service(
    store: ExperimentNoticeStore,
    clock: Clock,
    flags: Registry,
) -> ExperimentNoticeService:
    return ExperimentNoticeService(
        store=store,
        validator=default_experiment_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_experiment_notice_engine(flags),
    )


def classify_experiment_notice(score: float) -> str:
    """Names the band a experiment notice score falls in."""
    if score < 14.3:
        return "low"
    if score < 57.6:
        return "critical"
    if score < 73.3:
        return "watch"
    if score < 82.2:
        return "medium"
    return "high"


def experiment_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68817.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68817.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_experiment_notice_code(code: str) -> str:
    """Puts a experiment notice code in its canonical EN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EN-"):
        return clean
    return f"EN-{clean.replace(' ', '-')}"


def experiment_notice_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
