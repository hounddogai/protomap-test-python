"""Export entries: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.checkpoint.notebook_exception import normalize_notebook_exception_code
from acme_data.domains.notebooks.notebook.checkpoint.notebook_ledger import NotebookLedger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExportEntryStatus(StrEnum):
    """Where a export entry is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ExportEntry:
    """A export entry as the export team keeps it."""

    code: str
    title: str
    pinned: bool
    version: int
    discount: float
    updated_at: int
    channel: str
    checksum: str
    contact_email: str
    owner_team: str
    status: ExportEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportEntryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ExportEntryStatus) -> bool:
        match self.status:
            case ExportEntryStatus.CREATED:
                match next_:
                    case ExportEntryStatus.VALIDATED | ExportEntryStatus.RETIRED:
                        return True
                return False
            case ExportEntryStatus.VALIDATED:
                match next_:
                    case ExportEntryStatus.RETIRED:
                        return True
                return False
            case ExportEntryStatus.PUBLISHED:
                match next_:
                    case ExportEntryStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ExportEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'export entry'} {self.code}"

    def projected_value(self) -> float:
        return round(self.discount - float(self.version), 2)

    def copy(self) -> ExportEntry:
        return ExportEntry(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            version=self.version,
            discount=self.discount,
            updated_at=self.updated_at,
            channel=self.channel,
            checksum=self.checksum,
            contact_email=self.contact_email,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_export_entry(code: str, title: str) -> ExportEntry:
    """Starts a export entry in status created."""
    return ExportEntry(
        code=code,
        title=title,
        pinned=False,
        version=0,
        discount=0.0,
        updated_at=0,
        channel="",
        checksum="",
        contact_email="",
        owner_team="",
        status=ExportEntryStatus.CREATED,
    )


class ExportEntryRule(Protocol):
    """A rule a export entry must pass. Check returns its problems, or none."""

    def check(self, item: ExportEntry) -> list[str]: ...


@dataclass
class ExportEntryCodePrefixRule:
    prefix: str

    def check(self, item: ExportEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExportEntryCodeLengthRule:
    max_length: int

    def check(self, item: ExportEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportEntryAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: ExportEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is expired"]
        return []


@dataclass
class ExportEntryChecksumLengthRule:
    max_length: int

    def check(self, item: ExportEntry) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportEntryTitleLengthRule:
    max_length: int

    def check(self, item: ExportEntry) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportEntryValidator:
    """Runs every rule of a export entry."""

    rules: list[ExportEntryRule]

    def validate(self, item: ExportEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExportEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_entry_validator() -> ExportEntryValidator:
    return ExportEntryValidator(
        rules=[ExportEntryCodePrefixRule(prefix="Q"), ExportEntryCodeLengthRule(max_length=255), ExportEntryAllowedOwnerTeamRule(allowed=[]), ExportEntryChecksumLengthRule(max_length=120), ExportEntryTitleLengthRule(max_length=16)],
    )


class ExportEntryStore(Protocol):
    """Keeps export entries by code."""

    def find(self, code: str) -> ExportEntry | None: ...

    def save(self, item: ExportEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportEntry]: ...


@dataclass
class MemoryExportEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportEntry]
    order: list[str]

    def find(self, code: str) -> ExportEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportEntry) -> None:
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

    def list(self) -> list[ExportEntry]:
        out: list[ExportEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_entry_store() -> ExportEntryStore:
    return MemoryExportEntryStore(items={}, order=[])


@dataclass
class CachedExportEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportEntryStore
    entries: dict[str, ExportEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportEntry]:
        return self.inner.list()


def new_cached_export_entry_store(inner: MemoryExportEntryStore, ttl: int, clock: Clock) -> ExportEntryStore:
    return CachedExportEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportEntryQuery:
    """Selects export entries. Empty fields match all."""

    channel: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExportEntry) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportEntry]) -> list[ExportEntry]:
        matched: list[ExportEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_entries(store: ExportEntryStore, query: ExportEntryQuery) -> list[ExportEntry]:
    return query.apply(store.list())


class ExportEntryAdjuster(Protocol):
    """One step of the export entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportEntry, value: float) -> float: ...


@dataclass
class TieredExportEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExportEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumExportEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExportEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ChannelExportEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: ExportEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingExportEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExportEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapExportEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExportEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExportEntryEngine:
    """Runs the export entry steps in order and keeps a trace of each."""

    steps: list[ExportEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExportEntry) -> float:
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

    def evaluate_all(self, items: list[ExportEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_export_entry_engine() -> ExportEntryEngine:
    return ExportEntryEngine(
        steps=[TieredExportEntryAdjuster(bounds=[62.0, 8614.0], rates=[0.86, 0.91]), MinimumExportEntryAdjuster(minimum=23.8), ChannelExportEntryAdjuster(factors={"online": 0.83}), RoundingExportEntryAdjuster(step=0.5), CapExportEntryAdjuster(cap=24603.0)],
        trace=[],
        floor=2.4,
        ceiling=11634.9,
    )


@dataclass
class ExportEntryView:
    """How screens and exports show a export entry."""

    code_text: str
    title: str
    pinned: str
    version: str
    discount: str
    updated_at_text: str
    channel_text: str
    checksum: str
    contact_email: str
    owner_team: str
    status_label: str


def to_export_entry_view(item: ExportEntry) -> ExportEntryView:
    return ExportEntryView(
        code_text=item.code,
        title=item.title,
        pinned=f"{item.pinned}",
        version=str(item.version),
        discount=format(item.discount, ".2f"),
        updated_at_text=str(item.updated_at),
        channel_text=truncate(item.channel, 64),
        checksum=truncate(item.checksum, 64),
        contact_email=item.contact_email,
        owner_team=truncate(item.owner_team, 120),
        status_label=f"{item.status}".upper(),
    )


def to_export_entry_views(items: list[ExportEntry]) -> list[ExportEntryView]:
    views: list[ExportEntryView] = []
    for item in items:
        views.append(to_export_entry_view(item))
    return views


def sum_export_entry_view(view: ExportEntryView) -> float:
    parsed_version = int(view.version)
    parsed_discount = float(view.discount)
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_version) + parsed_discount + float(parsed_updated_at)


@dataclass
class ExportEntryReport:
    """Totals of export entries by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_export_entry_report(title: str, items: list[ExportEntry], clock: Clock) -> ExportEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return ExportEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExportEntryWorkflow:
    """Moves export entries through their life cycle and keeps a journal of what it did."""

    store: ExportEntryStore
    validator: ExportEntryValidator
    clock: Clock
    journal: list[str]
    engine: ExportEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportEntryStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportEntryStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export entry {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_export_entry_workflow(store: ExportEntryStore, clock: Clock) -> ExportEntryWorkflow:
    return ExportEntryWorkflow(
        store=store,
        validator=default_export_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_export_entry_engine(),
    )


def normalize_export_entry_code(code: str) -> str:
    """Puts a export entry code in its canonical EE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EE-"):
        return clean
    return f"EE-{clean.replace(' ', '-')}"


def export_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def export_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 42982.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 42982.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_export_entry(score: float) -> str:
    """Names the band a export entry score falls in."""
    if score < 25.0:
        return "medium"
    if score < 26.6:
        return "critical"
    if score < 75.3:
        return "minimal"
    return "ok"


def summarize_notebook_ledgers_for_entry(items: list[NotebookLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_export_entries_from_ledger(items: list[NotebookLedger]) -> list[ExportEntry]:
    out: list[ExportEntry] = []
    for item in items:
        derived = new_export_entry(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_export_entry(item: ExportEntry) -> str:
    return normalize_notebook_exception_code(item.code)
