"""Tiered query cost records: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredQueryCostRecordStatus(StrEnum):
    """Where a tiered query cost record is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredQueryCostRecord:
    """A tiered query cost record. Its code is unique within a tenant."""

    code: str
    label: str
    version: int
    owner_team: str
    minimum: float
    status: TieredQueryCostRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredQueryCostRecordStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredQueryCostRecordStatus) -> bool:
        match self.status:
            case TieredQueryCostRecordStatus.OPEN:
                match next_:
                    case TieredQueryCostRecordStatus.IN_REVIEW:
                        return True
                return False
            case TieredQueryCostRecordStatus.IN_REVIEW:
                match next_:
                    case TieredQueryCostRecordStatus.REOPENED:
                        return True
                return False
            case TieredQueryCostRecordStatus.RESOLVED:
                match next_:
                    case TieredQueryCostRecordStatus.ARCHIVED:
                        return True
                return False
            case TieredQueryCostRecordStatus.REOPENED:
                match next_:
                    case TieredQueryCostRecordStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredQueryCostRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered query cost record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_volume(self) -> float:
        return round(self.minimum - float(self.version), 2)

    def copy(self) -> TieredQueryCostRecord:
        return TieredQueryCostRecord(
            code=self.code,
            label=self.label,
            version=self.version,
            owner_team=self.owner_team,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_tiered_query_cost_record(code: str, label: str) -> TieredQueryCostRecord:
    """Starts a tiered query cost record in status open."""
    return TieredQueryCostRecord(
        code=code,
        label=label,
        version=0,
        owner_team="",
        minimum=0.0,
        status=TieredQueryCostRecordStatus.OPEN,
    )


class TieredQueryCostRecordRule(Protocol):
    """A rule a tiered query cost record must pass. Check returns its problems, or none."""

    def check(self, item: TieredQueryCostRecord) -> list[str]: ...


@dataclass
class TieredQueryCostRecordVersionRangeRule:
    min: int
    max: int

    def check(self, item: TieredQueryCostRecord) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class TieredQueryCostRecordCodePrefixRule:
    prefix: str

    def check(self, item: TieredQueryCostRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredQueryCostRecordLabelLengthRule:
    max_length: int

    def check(self, item: TieredQueryCostRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredQueryCostRecordAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredQueryCostRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class TieredQueryCostRecordOwnerTeamLengthRule:
    max_length: int

    def check(self, item: TieredQueryCostRecord) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredQueryCostRecordMinimumRangeRule:
    min: float
    max: float

    def check(self, item: TieredQueryCostRecord) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredQueryCostRecordValidator:
    """Runs every rule of a tiered query cost record."""

    rules: list[TieredQueryCostRecordRule]

    def validate(self, item: TieredQueryCostRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredQueryCostRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredQueryCostRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_query_cost_record_validator() -> TieredQueryCostRecordValidator:
    return TieredQueryCostRecordValidator(
        rules=[TieredQueryCostRecordVersionRangeRule(min=32, max=86400), TieredQueryCostRecordCodePrefixRule(prefix="REF"), TieredQueryCostRecordLabelLengthRule(max_length=64), TieredQueryCostRecordAllowedCodeRule(allowed=["manual"]), TieredQueryCostRecordOwnerTeamLengthRule(max_length=1000), TieredQueryCostRecordMinimumRangeRule(min=10.0, max=2820.2)],
    )


class TieredQueryCostRecordStore(Protocol):
    """Keeps tiered query cost records by code."""

    def find(self, code: str) -> TieredQueryCostRecord | None: ...

    def save(self, item: TieredQueryCostRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredQueryCostRecord]: ...


@dataclass
class MemoryTieredQueryCostRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredQueryCostRecord]
    order: list[str]

    def find(self, code: str) -> TieredQueryCostRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredQueryCostRecord) -> None:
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

    def list(self) -> list[TieredQueryCostRecord]:
        out: list[TieredQueryCostRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_query_cost_record_store() -> TieredQueryCostRecordStore:
    return MemoryTieredQueryCostRecordStore(items={}, order=[])


@dataclass
class CachedTieredQueryCostRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredQueryCostRecordStore
    entries: dict[str, TieredQueryCostRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredQueryCostRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredQueryCostRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredQueryCostRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredQueryCostRecord]:
        return self.inner.list()


def new_cached_tiered_query_cost_record_store(
    inner: MemoryTieredQueryCostRecordStore,
    ttl: int,
    clock: Clock,
) -> TieredQueryCostRecordStore:
    return CachedTieredQueryCostRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredQueryCostRecordQuery:
    """Selects tiered query cost records. Empty fields match all."""

    owner_team: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredQueryCostRecord) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredQueryCostRecord]) -> list[TieredQueryCostRecord]:
        matched: list[TieredQueryCostRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_query_cost_records(
    store: TieredQueryCostRecordStore,
    query: TieredQueryCostRecordQuery,
) -> list[TieredQueryCostRecord]:
    return query.apply(store.list())


class TieredQueryCostRecordFactor(Protocol):
    """One step of the tiered query cost record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredQueryCostRecord, value: float) -> float: ...


@dataclass
class PercentTieredQueryCostRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredQueryCostRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTieredQueryCostRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredQueryCostRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredQueryCostRecordMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: TieredQueryCostRecord, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class TieredQueryCostRecordEngine:
    """Runs the tiered query cost record steps in order and keeps a trace of each."""

    steps: list[TieredQueryCostRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredQueryCostRecord) -> float:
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

    def evaluate_all(self, items: list[TieredQueryCostRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_query_cost_record_engine() -> TieredQueryCostRecordEngine:
    return TieredQueryCostRecordEngine(
        steps=[PercentTieredQueryCostRecordAdjuster(percent=5.6), CapTieredQueryCostRecordAdjuster(cap=5485.0), TieredQueryCostRecordMinimumOffsetAdjuster(weight=1.02)],
        trace=[],
        floor=2.4,
        ceiling=17172.0,
    )


@dataclass
class TieredQueryCostRecordView:
    """How screens and exports show a tiered query cost record."""

    code: str
    label_text: str
    version: str
    owner_team_text: str
    minimum: str
    status_label: str


def to_tiered_query_cost_record_view(item: TieredQueryCostRecord) -> TieredQueryCostRecordView:
    return TieredQueryCostRecordView(
        code=truncate(item.code, 120),
        label_text=item.label,
        version=str(item.version),
        owner_team_text=item.owner_team,
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_query_cost_record_views(items: list[TieredQueryCostRecord]) -> list[TieredQueryCostRecordView]:
    views: list[TieredQueryCostRecordView] = []
    for item in items:
        views.append(to_tiered_query_cost_record_view(item))
    return views


def sum_tiered_query_cost_record_view(view: TieredQueryCostRecordView) -> float:
    parsed_version = int(view.version)
    parsed_minimum = float(view.minimum)
    return float(parsed_version) + parsed_minimum


@dataclass
class TieredQueryCostRecordReport:
    """Totals of tiered query cost records by owner team."""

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


def build_tiered_query_cost_record_report(
    title: str,
    items: list[TieredQueryCostRecord],
    clock: Clock,
) -> TieredQueryCostRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return TieredQueryCostRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredQueryCostRecordManager:
    """Moves tiered query cost records through their life cycle and keeps a journal of what it did."""

    store: TieredQueryCostRecordStore
    validator: TieredQueryCostRecordValidator
    clock: Clock
    journal: list[str]
    engine: TieredQueryCostRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered query cost record {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredQueryCostRecordStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered query cost record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredQueryCostRecordStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered query cost record {code} not found")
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


def new_tiered_query_cost_record_manager(
    store: TieredQueryCostRecordStore,
    clock: Clock,
) -> TieredQueryCostRecordManager:
    return TieredQueryCostRecordManager(
        store=store,
        validator=default_tiered_query_cost_record_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_query_cost_record_engine(),
    )


def normalize_tiered_query_cost_record_code(code: str) -> str:
    """Puts a tiered query cost record code in its canonical TQCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TQCR-"):
        return clean
    return f"TQCR-{clean.replace(' ', '-')}"


def tiered_query_cost_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.74
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_query_cost_record_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
