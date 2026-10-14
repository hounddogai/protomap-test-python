"""Lenient access request entries: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.snapshot.masking_rule_override import MaskingRuleOverride
from acme_data.domains.governance.masking_rule.snapshot.masking_rule_snapshot import classify_masking_rule_snapshot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientAccessRequestEntryStatus(StrEnum):
    """Where a lenient access request entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientAccessRequestEntry:
    """A lenient access request entry as the access request team keeps it."""

    code: str
    title: str
    row_count: int
    window_days: int
    source: str
    status: LenientAccessRequestEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientAccessRequestEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientAccessRequestEntryStatus) -> bool:
        match self.status:
            case LenientAccessRequestEntryStatus.REQUESTED:
                match next_:
                    case LenientAccessRequestEntryStatus.EXPIRED:
                        return True
                return False
            case LenientAccessRequestEntryStatus.GRANTED:
                return next_ == LenientAccessRequestEntryStatus.REVOKED or next_ == LenientAccessRequestEntryStatus.EXPIRED
            case LenientAccessRequestEntryStatus.REVOKED:
                return next_ == LenientAccessRequestEntryStatus.EXPIRED
        return False

    def move_to(self, next_: LenientAccessRequestEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient access request entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_load(self) -> float:
        return round(float(self.row_count) - float(self.window_days), 2)

    def copy(self) -> LenientAccessRequestEntry:
        return LenientAccessRequestEntry(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            window_days=self.window_days,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_lenient_access_request_entry(code: str, title: str) -> LenientAccessRequestEntry:
    """Starts a lenient access request entry in status requested."""
    return LenientAccessRequestEntry(
        code=code,
        title=title,
        row_count=0,
        window_days=0,
        source="",
        status=LenientAccessRequestEntryStatus.REQUESTED,
    )


class LenientAccessRequestEntryRule(Protocol):
    """A rule a lenient access request entry must pass. Check returns its problems, or none."""

    def check(self, item: LenientAccessRequestEntry) -> list[str]: ...


@dataclass
class LenientAccessRequestEntryWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: LenientAccessRequestEntry) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class LenientAccessRequestEntryRequiredSourceRule:
    message: str

    def check(self, item: LenientAccessRequestEntry) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientAccessRequestEntrySourceLengthRule:
    max_length: int

    def check(self, item: LenientAccessRequestEntry) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientAccessRequestEntryValidator:
    """Runs every rule of a lenient access request entry."""

    rules: list[LenientAccessRequestEntryRule]

    def validate(self, item: LenientAccessRequestEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientAccessRequestEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientAccessRequestEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_access_request_entry_validator() -> LenientAccessRequestEntryValidator:
    return LenientAccessRequestEntryValidator(
        rules=[LenientAccessRequestEntryWindowDaysRangeRule(min=86400, max=86400), LenientAccessRequestEntryRequiredSourceRule(message="lenient access request entry needs a value"), LenientAccessRequestEntrySourceLengthRule(max_length=255)],
    )


class LenientAccessRequestEntryStore(Protocol):
    """Keeps lenient access request entries by code."""

    def find(self, code: str) -> LenientAccessRequestEntry | None: ...

    def save(self, item: LenientAccessRequestEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientAccessRequestEntry]: ...


@dataclass
class MemoryLenientAccessRequestEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientAccessRequestEntry]
    order: list[str]

    def find(self, code: str) -> LenientAccessRequestEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientAccessRequestEntry) -> None:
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

    def list(self) -> list[LenientAccessRequestEntry]:
        out: list[LenientAccessRequestEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_access_request_entry_store() -> LenientAccessRequestEntryStore:
    return MemoryLenientAccessRequestEntryStore(items={}, order=[])


@dataclass
class CachedLenientAccessRequestEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientAccessRequestEntryStore
    entries: dict[str, LenientAccessRequestEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientAccessRequestEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientAccessRequestEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientAccessRequestEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientAccessRequestEntry]:
        return self.inner.list()


def new_cached_lenient_access_request_entry_store(
    inner: MemoryLenientAccessRequestEntryStore,
    ttl: int,
    clock: Clock,
) -> LenientAccessRequestEntryStore:
    return CachedLenientAccessRequestEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientAccessRequestEntryQuery:
    """Selects lenient access request entries. Empty fields match all."""

    source: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientAccessRequestEntry) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientAccessRequestEntry]) -> list[LenientAccessRequestEntry]:
        matched: list[LenientAccessRequestEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_access_request_entries(
    store: LenientAccessRequestEntryStore,
    query: LenientAccessRequestEntryQuery,
) -> list[LenientAccessRequestEntry]:
    return query.apply(store.list())


class LenientAccessRequestEntryAdjuster(Protocol):
    """One step of the lenient access request entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientAccessRequestEntry, value: float) -> float: ...


@dataclass
class MinimumLenientAccessRequestEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientAccessRequestEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientAccessRequestEntryRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: LenientAccessRequestEntry, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class PercentLenientAccessRequestEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientAccessRequestEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceLenientAccessRequestEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: LenientAccessRequestEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLenientAccessRequestEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientAccessRequestEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientAccessRequestEntryEngine:
    """Runs the lenient access request entry steps in order and keeps a trace of each."""

    steps: list[LenientAccessRequestEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientAccessRequestEntry) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientAccessRequestEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_access_request_entry_engine() -> LenientAccessRequestEntryEngine:
    return LenientAccessRequestEntryEngine(
        steps=[MinimumLenientAccessRequestEntryAdjuster(minimum=45.3), LenientAccessRequestEntryRowCountOffsetAdjuster(weight=0.13), PercentLenientAccessRequestEntryAdjuster(percent=10.8), SourceLenientAccessRequestEntryAdjuster(factors={"south": 0.94, "retail": 1.3}), RoundingLenientAccessRequestEntryAdjuster(step=1.0)],
        trace=[],
        floor=1.7,
        ceiling=50289.9,
    )


@dataclass
class LenientAccessRequestEntryView:
    """How screens and exports show a lenient access request entry."""

    code_text: str
    title_text: str
    row_count_text: str
    window_days: str
    source_text: str
    status_label: str


def to_lenient_access_request_entry_view(item: LenientAccessRequestEntry) -> LenientAccessRequestEntryView:
    return LenientAccessRequestEntryView(
        code_text=item.code,
        title_text=item.title,
        row_count_text=str(item.row_count),
        window_days=str(item.window_days),
        source_text=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_access_request_entry_views(
    items: list[LenientAccessRequestEntry],
) -> list[LenientAccessRequestEntryView]:
    views: list[LenientAccessRequestEntryView] = []
    for item in items:
        views.append(to_lenient_access_request_entry_view(item))
    return views


def sum_lenient_access_request_entry_view(view: LenientAccessRequestEntryView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_window_days = int(view.window_days)
    return float(parsed_row_count) + float(parsed_window_days)


@dataclass
class LenientAccessRequestEntryReport:
    """Totals of lenient access request entries by source."""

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


def build_lenient_access_request_entry_report(
    title: str,
    items: list[LenientAccessRequestEntry],
    clock: Clock,
) -> LenientAccessRequestEntryReport:
    groups: dict[str, list[LenientAccessRequestEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientAccessRequestEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return LenientAccessRequestEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientAccessRequestEntryManager:
    """Moves lenient access request entries through their life cycle and keeps a journal of what it did."""

    store: LenientAccessRequestEntryStore
    validator: LenientAccessRequestEntryValidator
    clock: Clock
    journal: list[str]
    engine: LenientAccessRequestEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient access request entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientAccessRequestEntryStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient access request entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientAccessRequestEntryStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient access request entry {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_lenient_access_request_entry_manager(
    store: LenientAccessRequestEntryStore,
    clock: Clock,
) -> LenientAccessRequestEntryManager:
    return LenientAccessRequestEntryManager(
        store=store,
        validator=default_lenient_access_request_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_access_request_entry_engine(),
    )


def lenient_access_request_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_lenient_access_request_entry_code(code: str) -> str:
    """Puts a lenient access request entry code in its canonical LARE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LARE-"):
        return clean
    return f"LARE-{clean.replace(' ', '-')}"


def summarize_masking_rule_overrides_for_entry(items: list[MaskingRuleOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_lenient_access_request_entries_from_override(
    items: list[MaskingRuleOverride],
) -> list[LenientAccessRequestEntry]:
    out: list[LenientAccessRequestEntry] = []
    for item in items:
        derived = new_lenient_access_request_entry(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_lenient_access_request_entry(item: LenientAccessRequestEntry) -> str:
    return classify_masking_rule_snapshot(item.effective_load())
