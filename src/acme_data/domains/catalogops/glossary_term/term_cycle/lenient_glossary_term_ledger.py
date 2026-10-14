"""Lenient glossary term ledgers: the record, its validation rules, stores, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.lenient_term_notice.lenient_glossary_term_notice import (
    LenientGlossaryTermNotice,
)
from acme_data.domains.catalogops.glossary_term.lenient_term_notice.tiered_glossary_term_exception import (
    tiered_glossary_term_exception_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientGlossaryTermLedgerStatus(StrEnum):
    """Where a lenient glossary term ledger is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientGlossaryTermLedger:
    """One lenient glossary term ledger, with what the planners need to act on it."""

    code: str
    label: str
    cost: float
    ceiling: float
    grace_days: int
    accuracy: float
    minimum: float
    amount: float
    category: str
    status: LenientGlossaryTermLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientGlossaryTermLedgerStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientGlossaryTermLedgerStatus) -> bool:
        match self.status:
            case LenientGlossaryTermLedgerStatus.CREATED:
                match next_:
                    case LenientGlossaryTermLedgerStatus.VALIDATED:
                        return True
                return False
            case LenientGlossaryTermLedgerStatus.VALIDATED:
                match next_:
                    case LenientGlossaryTermLedgerStatus.PUBLISHED:
                        return True
                return False
            case LenientGlossaryTermLedgerStatus.PUBLISHED:
                return next_ == LenientGlossaryTermLedgerStatus.RETIRED
        return False

    def move_to(self, next_: LenientGlossaryTermLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient glossary term ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_exposure(self) -> float:
        return round(self.ceiling - self.minimum, 2)

    def copy(self) -> LenientGlossaryTermLedger:
        return LenientGlossaryTermLedger(
            code=self.code,
            label=self.label,
            cost=self.cost,
            ceiling=self.ceiling,
            grace_days=self.grace_days,
            accuracy=self.accuracy,
            minimum=self.minimum,
            amount=self.amount,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_lenient_glossary_term_ledger(code: str, label: str) -> LenientGlossaryTermLedger:
    """Starts a lenient glossary term ledger in status created."""
    return LenientGlossaryTermLedger(
        code=code,
        label=label,
        cost=0.0,
        ceiling=0.0,
        grace_days=0,
        accuracy=0.0,
        minimum=0.0,
        amount=0.0,
        category="",
        status=LenientGlossaryTermLedgerStatus.CREATED,
    )


class LenientGlossaryTermLedgerRule(Protocol):
    """A rule a lenient glossary term ledger must pass. Check returns its problems, or none."""

    def check(self, item: LenientGlossaryTermLedger) -> list[str]: ...


@dataclass
class LenientGlossaryTermLedgerCodePrefixRule:
    prefix: str

    def check(self, item: LenientGlossaryTermLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientGlossaryTermLedgerAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LenientGlossaryTermLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class LenientGlossaryTermLedgerLabelLengthRule:
    max_length: int

    def check(self, item: LenientGlossaryTermLedger) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientGlossaryTermLedgerValidator:
    """Runs every rule of a lenient glossary term ledger."""

    rules: list[LenientGlossaryTermLedgerRule]

    def validate(self, item: LenientGlossaryTermLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientGlossaryTermLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientGlossaryTermLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_glossary_term_ledger_validator() -> LenientGlossaryTermLedgerValidator:
    return LenientGlossaryTermLedgerValidator(
        rules=[LenientGlossaryTermLedgerCodePrefixRule(prefix="ACM"), LenientGlossaryTermLedgerAllowedCodeRule(allowed=["rolling", "tiered"]), LenientGlossaryTermLedgerLabelLengthRule(max_length=32)],
    )


class LenientGlossaryTermLedgerStore(Protocol):
    """Keeps lenient glossary term ledgers by code."""

    def find(self, code: str) -> LenientGlossaryTermLedger | None: ...

    def save(self, item: LenientGlossaryTermLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientGlossaryTermLedger]: ...


@dataclass
class MemoryLenientGlossaryTermLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientGlossaryTermLedger]
    order: list[str]

    def find(self, code: str) -> LenientGlossaryTermLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientGlossaryTermLedger) -> None:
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

    def list(self) -> list[LenientGlossaryTermLedger]:
        out: list[LenientGlossaryTermLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_glossary_term_ledger_store() -> LenientGlossaryTermLedgerStore:
    return MemoryLenientGlossaryTermLedgerStore(items={}, order=[])


@dataclass
class CachedLenientGlossaryTermLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientGlossaryTermLedgerStore
    entries: dict[str, LenientGlossaryTermLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientGlossaryTermLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientGlossaryTermLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientGlossaryTermLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientGlossaryTermLedger]:
        return self.inner.list()


def new_cached_lenient_glossary_term_ledger_store(
    inner: MemoryLenientGlossaryTermLedgerStore,
    ttl: int,
    clock: Clock,
) -> LenientGlossaryTermLedgerStore:
    return CachedLenientGlossaryTermLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientGlossaryTermLedgerQuery:
    """Selects lenient glossary term ledgers. Empty fields match all."""

    category: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientGlossaryTermLedger) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientGlossaryTermLedger]) -> list[LenientGlossaryTermLedger]:
        matched: list[LenientGlossaryTermLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_glossary_term_ledgers(
    store: LenientGlossaryTermLedgerStore,
    query: LenientGlossaryTermLedgerQuery,
) -> list[LenientGlossaryTermLedger]:
    return query.apply(store.list())


@dataclass
class LenientGlossaryTermLedgerView:
    """How screens and exports show a lenient glossary term ledger."""

    code: str
    label: str
    cost: str
    ceiling: str
    grace_days: str
    accuracy_text: str
    minimum: str
    amount: str
    category: str
    status_label: str


def to_lenient_glossary_term_ledger_view(item: LenientGlossaryTermLedger) -> LenientGlossaryTermLedgerView:
    return LenientGlossaryTermLedgerView(
        code=item.code,
        label=item.label,
        cost=format(item.cost, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        grace_days=str(item.grace_days),
        accuracy_text=format(item.accuracy, ".2f"),
        minimum=format(item.minimum, ".2f"),
        amount=format(item.amount, ".2f"),
        category=truncate(item.category, 120),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_glossary_term_ledger_views(
    items: list[LenientGlossaryTermLedger],
) -> list[LenientGlossaryTermLedgerView]:
    views: list[LenientGlossaryTermLedgerView] = []
    for item in items:
        views.append(to_lenient_glossary_term_ledger_view(item))
    return views


def sum_lenient_glossary_term_ledger_view(view: LenientGlossaryTermLedgerView) -> float:
    parsed_cost = float(view.cost)
    parsed_ceiling = float(view.ceiling)
    parsed_grace_days = int(view.grace_days)
    return parsed_cost + parsed_ceiling + float(parsed_grace_days)


@dataclass
class LenientGlossaryTermLedgerReport:
    """Totals of lenient glossary term ledgers by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_lenient_glossary_term_ledger_report(
    title: str,
    items: list[LenientGlossaryTermLedger],
    clock: Clock,
) -> LenientGlossaryTermLedgerReport:
    groups: dict[str, list[LenientGlossaryTermLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientGlossaryTermLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return LenientGlossaryTermLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientGlossaryTermLedgerDesk:
    """Moves lenient glossary term ledgers through their life cycle and keeps a journal of what it did."""

    store: LenientGlossaryTermLedgerStore
    validator: LenientGlossaryTermLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient glossary term ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientGlossaryTermLedgerStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient glossary term ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientGlossaryTermLedgerStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_lenient_glossary_term_ledger_desk(
    store: LenientGlossaryTermLedgerStore,
    clock: Clock,
) -> LenientGlossaryTermLedgerDesk:
    return LenientGlossaryTermLedgerDesk(
        store=store,
        validator=default_lenient_glossary_term_ledger_validator(),
        clock=clock,
        journal=[],
    )


def normalize_lenient_glossary_term_ledger_code(code: str) -> str:
    """Puts a lenient glossary term ledger code in its canonical LGTL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LGTL-"):
        return clean
    return f"LGTL-{clean.replace(' ', '-')}"


def lenient_glossary_term_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_glossary_term_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4932.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4932.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_glossary_term_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def summarize_lenient_glossary_term_notices_for_ledger(items: list[LenientGlossaryTermNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_lenient_glossary_term_ledgers_from_notice(
    items: list[LenientGlossaryTermNotice],
) -> list[LenientGlossaryTermLedger]:
    out: list[LenientGlossaryTermLedger] = []
    for item in items:
        derived = new_lenient_glossary_term_ledger(item.code + "-plan", item.label())
        out.append(derived)
    return out


def apply_lenient_glossary_term_ledger(item: LenientGlossaryTermLedger) -> str:
    return tiered_glossary_term_exception_bucket(item.net_exposure())
