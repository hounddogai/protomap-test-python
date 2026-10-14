"""Glossary term slots: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlossaryTermSlotStatus(StrEnum):
    """Where a glossary term slot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlossaryTermSlot:
    """A glossary term slot as the glossary term team keeps it."""

    code: str
    title: str
    region: str
    summary: str
    budget: float
    status: GlossaryTermSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermSlotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermSlotStatus) -> bool:
        match self.status:
            case GlossaryTermSlotStatus.NEW:
                return next_ == GlossaryTermSlotStatus.QUEUED or next_ == GlossaryTermSlotStatus.FAILED
            case GlossaryTermSlotStatus.QUEUED:
                return next_ == GlossaryTermSlotStatus.DONE
            case GlossaryTermSlotStatus.RUNNING:
                match next_:
                    case GlossaryTermSlotStatus.DONE | GlossaryTermSlotStatus.FAILED:
                        return True
                return False
            case GlossaryTermSlotStatus.DONE:
                return next_ == GlossaryTermSlotStatus.FAILED
        return False

    def move_to(self, next_: GlossaryTermSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.budget

    def copy(self) -> GlossaryTermSlot:
        return GlossaryTermSlot(
            code=self.code,
            title=self.title,
            region=self.region,
            summary=self.summary,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_glossary_term_slot(code: str, title: str) -> GlossaryTermSlot:
    """Starts a glossary term slot in status new."""
    return GlossaryTermSlot(
        code=code,
        title=title,
        region="",
        summary="",
        budget=0.0,
        status=GlossaryTermSlotStatus.NEW,
    )


class GlossaryTermSlotRule(Protocol):
    """A rule a glossary term slot must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermSlot) -> list[str]: ...


@dataclass
class GlossaryTermSlotSummaryLengthRule:
    max_length: int

    def check(self, item: GlossaryTermSlot) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermSlotBudgetRangeRule:
    min: float
    max: float

    def check(self, item: GlossaryTermSlot) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlossaryTermSlotCodePrefixRule:
    prefix: str

    def check(self, item: GlossaryTermSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlossaryTermSlotValidator:
    """Runs every rule of a glossary term slot."""

    rules: list[GlossaryTermSlotRule]

    def validate(self, item: GlossaryTermSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlossaryTermSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_slot_validator() -> GlossaryTermSlotValidator:
    return GlossaryTermSlotValidator(
        rules=[GlossaryTermSlotSummaryLengthRule(max_length=64), GlossaryTermSlotBudgetRangeRule(min=4.3, max=4018.2), GlossaryTermSlotCodePrefixRule(prefix="ACM")],
    )


class GlossaryTermSlotStore(Protocol):
    """Keeps glossary term slots by code."""

    def find(self, code: str) -> GlossaryTermSlot | None: ...

    def save(self, item: GlossaryTermSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermSlot]: ...


@dataclass
class MemoryGlossaryTermSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermSlot]
    order: list[str]

    def find(self, code: str) -> GlossaryTermSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermSlot) -> None:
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

    def list(self) -> list[GlossaryTermSlot]:
        out: list[GlossaryTermSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_slot_store() -> GlossaryTermSlotStore:
    return MemoryGlossaryTermSlotStore(items={}, order=[])


@dataclass
class CachedGlossaryTermSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermSlotStore
    entries: dict[str, GlossaryTermSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermSlot]:
        return self.inner.list()


def new_cached_glossary_term_slot_store(
    inner: MemoryGlossaryTermSlotStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermSlotStore:
    return CachedGlossaryTermSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GlossaryTermSlotQuery:
    """Selects glossary term slots. Empty fields match all."""

    region: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermSlot) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermSlot]) -> list[GlossaryTermSlot]:
        matched: list[GlossaryTermSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_slots(store: GlossaryTermSlotStore, query: GlossaryTermSlotQuery) -> list[GlossaryTermSlot]:
    return query.apply(store.list())


@dataclass
class GlossaryTermSlotView:
    """How screens and exports show a glossary term slot."""

    code: str
    title_text: str
    region: str
    summary_text: str
    budget: str
    status_label: str


def to_glossary_term_slot_view(item: GlossaryTermSlot) -> GlossaryTermSlotView:
    return GlossaryTermSlotView(
        code=item.code,
        title_text=truncate(item.title, 120),
        region=item.region,
        summary_text=item.summary,
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_slot_views(items: list[GlossaryTermSlot]) -> list[GlossaryTermSlotView]:
    views: list[GlossaryTermSlotView] = []
    for item in items:
        views.append(to_glossary_term_slot_view(item))
    return views


def sum_glossary_term_slot_view(view: GlossaryTermSlotView) -> float:
    parsed_budget = float(view.budget)
    return parsed_budget


@dataclass
class GlossaryTermSlotWorkflow:
    """Moves glossary term slots through their life cycle and keeps a journal of what it did."""

    store: GlossaryTermSlotStore
    validator: GlossaryTermSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlossaryTermSlotStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlossaryTermSlotStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_glossary_term_slot_workflow(store: GlossaryTermSlotStore, clock: Clock) -> GlossaryTermSlotWorkflow:
    return GlossaryTermSlotWorkflow(
        store=store,
        validator=default_glossary_term_slot_validator(),
        clock=clock,
        journal=[],
    )


def normalize_glossary_term_slot_code(code: str) -> str:
    """Puts a glossary term slot code in its canonical GTS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GTS-"):
        return clean
    return f"GTS-{clean.replace(' ', '-')}"


def probe_glossary_term_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("glossary-term-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
