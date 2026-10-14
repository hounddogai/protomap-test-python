"""Lenient schedule ledgers: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.manifests.lenient_parameter_draft import classify_lenient_parameter_draft
from acme_data.domains.notebooks.parameter.manifests.manual_parameter_audit import ManualParameterAudit
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientScheduleLedgerStatus(StrEnum):
    """Where a lenient schedule ledger is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientScheduleLedger:
    """A lenient schedule ledger as the schedule team keeps it."""

    code: str
    label: str
    batch_size: int
    margin: float
    score: float
    watermark: int
    status: LenientScheduleLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientScheduleLedgerStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientScheduleLedgerStatus) -> bool:
        match self.status:
            case LenientScheduleLedgerStatus.NEW:
                return next_ == LenientScheduleLedgerStatus.FAILED
            case LenientScheduleLedgerStatus.QUEUED:
                match next_:
                    case LenientScheduleLedgerStatus.RUNNING | LenientScheduleLedgerStatus.FAILED:
                        return True
                return False
            case LenientScheduleLedgerStatus.RUNNING:
                match next_:
                    case LenientScheduleLedgerStatus.FAILED:
                        return True
                return False
            case LenientScheduleLedgerStatus.DONE:
                return next_ == LenientScheduleLedgerStatus.FAILED
        return False

    def move_to(self, next_: LenientScheduleLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient schedule ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_load(self) -> float:
        return round(float(self.watermark) * self.score, 2)

    def copy(self) -> LenientScheduleLedger:
        return LenientScheduleLedger(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            margin=self.margin,
            score=self.score,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_schedule_ledger(code: str, label: str) -> LenientScheduleLedger:
    """Starts a lenient schedule ledger in status new."""
    return LenientScheduleLedger(
        code=code,
        label=label,
        batch_size=0,
        margin=0.0,
        score=0.0,
        watermark=0,
        status=LenientScheduleLedgerStatus.NEW,
    )


class LenientScheduleLedgerRule(Protocol):
    """A rule a lenient schedule ledger must pass. Check returns its problems, or none."""

    def check(self, item: LenientScheduleLedger) -> list[str]: ...


@dataclass
class LenientScheduleLedgerCodeLengthRule:
    max_length: int

    def check(self, item: LenientScheduleLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientScheduleLedgerMarginRangeRule:
    min: float
    max: float

    def check(self, item: LenientScheduleLedger) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientScheduleLedgerAllowedLabelRule:
    allowed: list[str]

    def check(self, item: LenientScheduleLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is below minimum"]
        return []


@dataclass
class LenientScheduleLedgerLabelLengthRule:
    max_length: int

    def check(self, item: LenientScheduleLedger) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientScheduleLedgerRequiredCodeRule:
    message: str

    def check(self, item: LenientScheduleLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientScheduleLedgerCodePrefixRule:
    prefix: str

    def check(self, item: LenientScheduleLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientScheduleLedgerValidator:
    """Runs every rule of a lenient schedule ledger."""

    rules: list[LenientScheduleLedgerRule]

    def validate(self, item: LenientScheduleLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientScheduleLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientScheduleLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_schedule_ledger_validator() -> LenientScheduleLedgerValidator:
    return LenientScheduleLedgerValidator(
        rules=[LenientScheduleLedgerCodeLengthRule(max_length=3600), LenientScheduleLedgerMarginRangeRule(min=2.4, max=1011.2), LenientScheduleLedgerAllowedLabelRule(allowed=["manual"]), LenientScheduleLedgerLabelLengthRule(max_length=1000), LenientScheduleLedgerRequiredCodeRule(message="lenient schedule ledger needs an entry"), LenientScheduleLedgerCodePrefixRule(prefix="Q")],
    )


class LenientScheduleLedgerStore(Protocol):
    """Keeps lenient schedule ledgers by code."""

    def find(self, code: str) -> LenientScheduleLedger | None: ...

    def save(self, item: LenientScheduleLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientScheduleLedger]: ...


@dataclass
class MemoryLenientScheduleLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientScheduleLedger]
    order: list[str]

    def find(self, code: str) -> LenientScheduleLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientScheduleLedger) -> None:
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

    def list(self) -> list[LenientScheduleLedger]:
        out: list[LenientScheduleLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_schedule_ledger_store() -> LenientScheduleLedgerStore:
    return MemoryLenientScheduleLedgerStore(items={}, order=[])


@dataclass
class CachedLenientScheduleLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientScheduleLedgerStore
    entries: dict[str, LenientScheduleLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientScheduleLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientScheduleLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientScheduleLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientScheduleLedger]:
        return self.inner.list()


def new_cached_lenient_schedule_ledger_store(
    inner: MemoryLenientScheduleLedgerStore,
    ttl: int,
    clock: Clock,
) -> LenientScheduleLedgerStore:
    return CachedLenientScheduleLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientScheduleLedgerQuery:
    """Selects lenient schedule ledgers. Empty fields match all."""

    label: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientScheduleLedger) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientScheduleLedger]) -> list[LenientScheduleLedger]:
        matched: list[LenientScheduleLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_schedule_ledgers(
    store: LenientScheduleLedgerStore,
    query: LenientScheduleLedgerQuery,
) -> list[LenientScheduleLedger]:
    return query.apply(store.list())


class LenientScheduleLedgerAdjuster(Protocol):
    """One step of the lenient schedule ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientScheduleLedger, value: float) -> float: ...


@dataclass
class CapLenientScheduleLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientScheduleLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelLenientScheduleLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: LenientScheduleLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLenientScheduleLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientScheduleLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedLenientScheduleLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientScheduleLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientScheduleLedgerEngine:
    """Runs the lenient schedule ledger steps in order and keeps a trace of each."""

    steps: list[LenientScheduleLedgerAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientScheduleLedger) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[LenientScheduleLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_schedule_ledger_engine(flags: Registry) -> LenientScheduleLedgerEngine:
    return LenientScheduleLedgerEngine(
        steps=[CapLenientScheduleLedgerAdjuster(cap=40921.0), LabelLenientScheduleLedgerAdjuster(factors={"central": 1.36, "west": 0.78, "east": 1.26}), RoundingLenientScheduleLedgerAdjuster(step=1.0), FlaggedLenientScheduleLedgerAdjuster(flags=flags, flag="lenient-schedule-ledger-pending", percent=7.5)],
        trace=[],
        floor=4.3,
        ceiling=31396.0,
    )


@dataclass
class LenientScheduleLedgerView:
    """How screens and exports show a lenient schedule ledger."""

    code: str
    label: str
    batch_size_text: str
    margin: str
    score_text: str
    watermark: str
    status_label: str


def to_lenient_schedule_ledger_view(item: LenientScheduleLedger) -> LenientScheduleLedgerView:
    return LenientScheduleLedgerView(
        code=item.code,
        label=item.label,
        batch_size_text=str(item.batch_size),
        margin=format(item.margin, ".2f"),
        score_text=format(item.score, ".2f"),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_schedule_ledger_views(items: list[LenientScheduleLedger]) -> list[LenientScheduleLedgerView]:
    views: list[LenientScheduleLedgerView] = []
    for item in items:
        views.append(to_lenient_schedule_ledger_view(item))
    return views


def sum_lenient_schedule_ledger_view(view: LenientScheduleLedgerView) -> float:
    parsed_batch_size = int(view.batch_size_text)
    parsed_margin = float(view.margin)
    parsed_score = float(view.score_text)
    return float(parsed_batch_size) + parsed_margin + parsed_score


@dataclass
class LenientScheduleLedgerReport:
    """Totals of lenient schedule ledgers by label."""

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


def build_lenient_schedule_ledger_report(
    title: str,
    items: list[LenientScheduleLedger],
    clock: Clock,
) -> LenientScheduleLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return LenientScheduleLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_schedule_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.11
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_schedule_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 58352.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 58352.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_schedule_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def normalize_lenient_schedule_ledger_code(code: str) -> str:
    """Puts a lenient schedule ledger code in its canonical LSL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LSL-"):
        return clean
    return f"LSL-{clean.replace(' ', '-')}"


def summarize_manual_parameter_audits_for_ledger(items: list[ManualParameterAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_lenient_schedule_ledgers_from_audit(items: list[ManualParameterAudit]) -> list[LenientScheduleLedger]:
    out: list[LenientScheduleLedger] = []
    for item in items:
        derived = new_lenient_schedule_ledger(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_lenient_schedule_ledger(item: LenientScheduleLedger) -> str:
    return classify_lenient_parameter_draft(item.projected_load())
