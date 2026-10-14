"""Variant ledgers: the record, its validation rules, stores, views, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.assignment.default_experiment_rollup import (
    DefaultExperimentRollup,
)
from acme_data.domains.experimentation.experiment.assignment.experiment_exception import (
    classify_experiment_exception,
)
from acme_data.domains.experimentation.guardrail.window.guardrail_snapshot import GuardrailSnapshot
from acme_data.domains.experimentation.guardrail.window.rolling_guardrail_window import (
    rolling_guardrail_window_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class VariantLedgerStatus(StrEnum):
    """Where a variant ledger is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class VariantLedger:
    """The record of a variant ledger and its current status."""

    code: str
    name: str
    margin: float
    tags: list[str]
    batch_size: int
    dataset_id: str
    floor_value: float
    active: bool
    status: VariantLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantLedgerStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: VariantLedgerStatus) -> bool:
        match self.status:
            case VariantLedgerStatus.REQUESTED:
                return next_ == VariantLedgerStatus.REVOKED
            case VariantLedgerStatus.GRANTED:
                return next_ == VariantLedgerStatus.EXPIRED
            case VariantLedgerStatus.REVOKED:
                match next_:
                    case VariantLedgerStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: VariantLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'variant ledger'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_volume(self) -> float:
        return round(self.floor_value * float(self.batch_size), 2)

    def copy(self) -> VariantLedger:
        return VariantLedger(
            code=self.code,
            name=self.name,
            margin=self.margin,
            tags=self.tags,
            batch_size=self.batch_size,
            dataset_id=self.dataset_id,
            floor_value=self.floor_value,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_variant_ledger(code: str, name: str) -> VariantLedger:
    """Starts a variant ledger in status requested."""
    return VariantLedger(
        code=code,
        name=name,
        margin=0.0,
        tags=[],
        batch_size=0,
        dataset_id="",
        floor_value=0.0,
        active=False,
        status=VariantLedgerStatus.REQUESTED,
    )


class VariantLedgerRule(Protocol):
    """A rule a variant ledger must pass. Check returns its problems, or none."""

    def check(self, item: VariantLedger) -> list[str]: ...


@dataclass
class VariantLedgerRequiredDatasetIdRule:
    message: str

    def check(self, item: VariantLedger) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantLedgerTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: VariantLedger) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class VariantLedgerFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: VariantLedger) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class VariantLedgerActiveGuardRule:
    limit: float

    def check(self, item: VariantLedger) -> list[str]:
        if item.active and item.margin > self.limit:
            return [f"margin {item.margin} exceeds {self.limit} while active"]
        return []


@dataclass
class VariantLedgerValidator:
    """Runs every rule of a variant ledger."""

    rules: list[VariantLedgerRule]

    def validate(self, item: VariantLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: VariantLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_ledger_validator() -> VariantLedgerValidator:
    return VariantLedgerValidator(
        rules=[VariantLedgerRequiredDatasetIdRule(message="variant ledger needs an entry"), VariantLedgerTagsLimitRule(max_count=255, banned=["regional"]), VariantLedgerFloorValueRangeRule(min=5.5, max=3119.8), VariantLedgerActiveGuardRule(limit=0.4)],
    )


class VariantLedgerStore(Protocol):
    """Keeps variant ledgers by code."""

    def find(self, code: str) -> VariantLedger | None: ...

    def save(self, item: VariantLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantLedger]: ...


@dataclass
class MemoryVariantLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantLedger]
    order: list[str]

    def find(self, code: str) -> VariantLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantLedger) -> None:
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

    def list(self) -> list[VariantLedger]:
        out: list[VariantLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_ledger_store() -> VariantLedgerStore:
    return MemoryVariantLedgerStore(items={}, order=[])


@dataclass
class CachedVariantLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantLedgerStore
    entries: dict[str, VariantLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantLedger]:
        return self.inner.list()


def new_cached_variant_ledger_store(inner: MemoryVariantLedgerStore, ttl: int, clock: Clock) -> VariantLedgerStore:
    return CachedVariantLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantLedgerQuery:
    """Selects variant ledgers. Empty fields match all."""

    name: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: VariantLedger) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantLedger]) -> list[VariantLedger]:
        matched: list[VariantLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_ledgers(store: VariantLedgerStore, query: VariantLedgerQuery) -> list[VariantLedger]:
    return query.apply(store.list())


@dataclass
class VariantLedgerView:
    """How screens and exports show a variant ledger."""

    code: str
    name: str
    margin: str
    batch_size: str
    dataset_id: str
    floor_value_text: str
    active: str
    status_label: str


def to_variant_ledger_view(item: VariantLedger) -> VariantLedgerView:
    return VariantLedgerView(
        code=item.code,
        name=truncate(item.name, 80),
        margin=format(item.margin, ".2f"),
        batch_size=str(item.batch_size),
        dataset_id=item.dataset_id,
        floor_value_text=format(item.floor_value, ".2f"),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_variant_ledger_views(items: list[VariantLedger]) -> list[VariantLedgerView]:
    views: list[VariantLedgerView] = []
    for item in items:
        views.append(to_variant_ledger_view(item))
    return views


def sum_variant_ledger_view(view: VariantLedgerView) -> float:
    parsed_margin = float(view.margin)
    parsed_batch_size = int(view.batch_size)
    parsed_floor_value = float(view.floor_value_text)
    return parsed_margin + float(parsed_batch_size) + parsed_floor_value


@dataclass
class VariantLedgerReport:
    """Totals of variant ledgers by name."""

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


def build_variant_ledger_report(title: str, items: list[VariantLedger], clock: Clock) -> VariantLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return VariantLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class VariantLedgerManager:
    """Moves variant ledgers through their life cycle and keeps a journal of what it did."""

    store: VariantLedgerStore
    validator: VariantLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(VariantLedgerStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(VariantLedgerStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_variant_ledger_manager(store: VariantLedgerStore, clock: Clock) -> VariantLedgerManager:
    return VariantLedgerManager(store=store, validator=default_variant_ledger_validator(), clock=clock, journal=[])


def variant_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def merge_variant_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_variant_ledger(score: float) -> str:
    """Names the band a variant ledger score falls in."""
    if score < 9.6:
        return "minimal"
    if score < 20.6:
        return "elevated"
    if score < 43.5:
        return "ok"
    if score < 73.4:
        return "low"
    return "medium"


def probe_variant_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("variant-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_default_experiment_rollups_for_ledger(items: list[DefaultExperimentRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_variant_ledgers_from_rollup(items: list[DefaultExperimentRollup]) -> list[VariantLedger]:
    out: list[VariantLedger] = []
    for item in items:
        derived = new_variant_ledger(item.code + "-draft", item.label())
        out.append(derived)
    return out


def plan_variant_ledger(item: VariantLedger) -> str:
    return classify_experiment_exception(item.effective_volume())


def summarize_guardrail_snapshots_for_ledger(items: list[GuardrailSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_variant_ledgers_from_snapshot(items: list[GuardrailSnapshot]) -> list[VariantLedger]:
    out: list[VariantLedger] = []
    for item in items:
        derived = new_variant_ledger(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def estimate_variant_ledger(item: VariantLedger) -> str:
    return rolling_guardrail_window_bucket(item.effective_volume())
