"""Legacy glossary term notices: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyGlossaryTermNoticeStatus(StrEnum):
    """Where a legacy glossary term notice is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyGlossaryTermNotice:
    """A legacy glossary term notice as the glossary term team keeps it."""

    code: str
    title: str
    reviewer: str
    priority: int
    quantity: int
    accuracy: float
    floor_value: float
    partition: str
    name: str
    amount: float
    status: LegacyGlossaryTermNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyGlossaryTermNoticeStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyGlossaryTermNoticeStatus) -> bool:
        match self.status:
            case LegacyGlossaryTermNoticeStatus.OPEN:
                match next_:
                    case LegacyGlossaryTermNoticeStatus.RESOLVED | LegacyGlossaryTermNoticeStatus.REOPENED:
                        return True
                return False
            case LegacyGlossaryTermNoticeStatus.IN_REVIEW:
                return next_ == LegacyGlossaryTermNoticeStatus.RESOLVED or next_ == LegacyGlossaryTermNoticeStatus.REOPENED
            case LegacyGlossaryTermNoticeStatus.RESOLVED:
                return next_ == LegacyGlossaryTermNoticeStatus.REOPENED
            case LegacyGlossaryTermNoticeStatus.REOPENED:
                return next_ == LegacyGlossaryTermNoticeStatus.ARCHIVED
        return False

    def move_to(self, next_: LegacyGlossaryTermNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy glossary term notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_volume(self) -> float:
        return round(float(self.quantity) * self.accuracy, 2)

    def copy(self) -> LegacyGlossaryTermNotice:
        return LegacyGlossaryTermNotice(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            priority=self.priority,
            quantity=self.quantity,
            accuracy=self.accuracy,
            floor_value=self.floor_value,
            partition=self.partition,
            name=self.name,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_glossary_term_notice(code: str, title: str) -> LegacyGlossaryTermNotice:
    """Starts a legacy glossary term notice in status open."""
    return LegacyGlossaryTermNotice(
        code=code,
        title=title,
        reviewer="",
        priority=0,
        quantity=0,
        accuracy=0.0,
        floor_value=0.0,
        partition="",
        name="",
        amount=0.0,
        status=LegacyGlossaryTermNoticeStatus.OPEN,
    )


class LegacyGlossaryTermNoticeRule(Protocol):
    """A rule a legacy glossary term notice must pass. Check returns its problems, or none."""

    def check(self, item: LegacyGlossaryTermNotice) -> list[str]: ...


@dataclass
class LegacyGlossaryTermNoticeAllowedTitleRule:
    allowed: list[str]

    def check(self, item: LegacyGlossaryTermNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is too long"]
        return []


@dataclass
class LegacyGlossaryTermNoticeCodeLengthRule:
    max_length: int

    def check(self, item: LegacyGlossaryTermNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyGlossaryTermNoticeFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: LegacyGlossaryTermNotice) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class LegacyGlossaryTermNoticeRequiredTitleRule:
    message: str

    def check(self, item: LegacyGlossaryTermNotice) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyGlossaryTermNoticePriorityRangeRule:
    min: int
    max: int

    def check(self, item: LegacyGlossaryTermNotice) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyGlossaryTermNoticeCodePrefixRule:
    prefix: str

    def check(self, item: LegacyGlossaryTermNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyGlossaryTermNoticeValidator:
    """Runs every rule of a legacy glossary term notice."""

    rules: list[LegacyGlossaryTermNoticeRule]

    def validate(self, item: LegacyGlossaryTermNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyGlossaryTermNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyGlossaryTermNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_glossary_term_notice_validator() -> LegacyGlossaryTermNoticeValidator:
    return LegacyGlossaryTermNoticeValidator(
        rules=[LegacyGlossaryTermNoticeAllowedTitleRule(allowed=["pending", "rolling", "tiered"]), LegacyGlossaryTermNoticeCodeLengthRule(max_length=64), LegacyGlossaryTermNoticeFloorValueRangeRule(min=3.6, max=2148.7), LegacyGlossaryTermNoticeRequiredTitleRule(message="legacy glossary term notice needs a value"), LegacyGlossaryTermNoticePriorityRangeRule(min=16, max=1000), LegacyGlossaryTermNoticeCodePrefixRule(prefix="X")],
    )


class LegacyGlossaryTermNoticeStore(Protocol):
    """Keeps legacy glossary term notices by code."""

    def find(self, code: str) -> LegacyGlossaryTermNotice | None: ...

    def save(self, item: LegacyGlossaryTermNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyGlossaryTermNotice]: ...


@dataclass
class MemoryLegacyGlossaryTermNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyGlossaryTermNotice]
    order: list[str]

    def find(self, code: str) -> LegacyGlossaryTermNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyGlossaryTermNotice) -> None:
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

    def list(self) -> list[LegacyGlossaryTermNotice]:
        out: list[LegacyGlossaryTermNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_glossary_term_notice_store() -> LegacyGlossaryTermNoticeStore:
    return MemoryLegacyGlossaryTermNoticeStore(items={}, order=[])


@dataclass
class CachedLegacyGlossaryTermNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyGlossaryTermNoticeStore
    entries: dict[str, LegacyGlossaryTermNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyGlossaryTermNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyGlossaryTermNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyGlossaryTermNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyGlossaryTermNotice]:
        return self.inner.list()


def new_cached_legacy_glossary_term_notice_store(
    inner: MemoryLegacyGlossaryTermNoticeStore,
    ttl: int,
    clock: Clock,
) -> LegacyGlossaryTermNoticeStore:
    return CachedLegacyGlossaryTermNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyGlossaryTermNoticeQuery:
    """Selects legacy glossary term notices. Empty fields match all."""

    title: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyGlossaryTermNotice) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyGlossaryTermNotice]) -> list[LegacyGlossaryTermNotice]:
        matched: list[LegacyGlossaryTermNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_glossary_term_notices(
    store: LegacyGlossaryTermNoticeStore,
    query: LegacyGlossaryTermNoticeQuery,
) -> list[LegacyGlossaryTermNotice]:
    return query.apply(store.list())


@dataclass
class LegacyGlossaryTermNoticeReport:
    """Totals of legacy glossary term notices by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_legacy_glossary_term_notice_report(
    title: str,
    items: list[LegacyGlossaryTermNotice],
    clock: Clock,
) -> LegacyGlossaryTermNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return LegacyGlossaryTermNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyGlossaryTermNoticeWorkflow:
    """Moves legacy glossary term notices through their life cycle and keeps a journal of what it did."""

    store: LegacyGlossaryTermNoticeStore
    validator: LegacyGlossaryTermNoticeValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy glossary term notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyGlossaryTermNoticeStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy glossary term notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyGlossaryTermNoticeStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_legacy_glossary_term_notice_workflow(
    store: LegacyGlossaryTermNoticeStore,
    clock: Clock,
) -> LegacyGlossaryTermNoticeWorkflow:
    return LegacyGlossaryTermNoticeWorkflow(
        store=store,
        validator=default_legacy_glossary_term_notice_validator(),
        clock=clock,
        journal=[],
    )


def normalize_legacy_glossary_term_notice_code(code: str) -> str:
    """Puts a legacy glossary term notice code in its canonical LGTN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LGTN-"):
        return clean
    return f"LGTN-{clean.replace(' ', '-')}"


def merge_legacy_glossary_term_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
