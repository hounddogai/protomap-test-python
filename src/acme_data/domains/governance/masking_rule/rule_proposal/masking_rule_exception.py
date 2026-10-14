"""Masking rule exceptions: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class MaskingRuleExceptionStatus(StrEnum):
    """Where a masking rule exception is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MaskingRuleException:
    """The record of a masking rule exception and its current status."""

    code: str
    title: str
    threshold: float
    archived: bool
    sequence: int
    status: MaskingRuleExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleExceptionStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleExceptionStatus) -> bool:
        match self.status:
            case MaskingRuleExceptionStatus.DRAFT:
                return next_ == MaskingRuleExceptionStatus.PENDING
            case MaskingRuleExceptionStatus.PENDING:
                return next_ == MaskingRuleExceptionStatus.CLOSED
            case MaskingRuleExceptionStatus.ACTIVE:
                match next_:
                    case MaskingRuleExceptionStatus.SUSPENDED | MaskingRuleExceptionStatus.CLOSED:
                        return True
                return False
            case MaskingRuleExceptionStatus.SUSPENDED:
                return next_ == MaskingRuleExceptionStatus.CLOSED
        return False

    def move_to(self, next_: MaskingRuleExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_exposure(self) -> float:
        return round(float(self.sequence) * self.threshold, 2)

    def copy(self) -> MaskingRuleException:
        return MaskingRuleException(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            archived=self.archived,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_masking_rule_exception(code: str, title: str) -> MaskingRuleException:
    """Starts a masking rule exception in status draft."""
    return MaskingRuleException(
        code=code,
        title=title,
        threshold=0.0,
        archived=False,
        sequence=0,
        status=MaskingRuleExceptionStatus.DRAFT,
    )


class MaskingRuleExceptionRule(Protocol):
    """A rule a masking rule exception must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleException) -> list[str]: ...


@dataclass
class MaskingRuleExceptionCodeLengthRule:
    max_length: int

    def check(self, item: MaskingRuleException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleExceptionTitleLengthRule:
    max_length: int

    def check(self, item: MaskingRuleException) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleExceptionAllowedTitleRule:
    allowed: list[str]

    def check(self, item: MaskingRuleException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class MaskingRuleExceptionValidator:
    """Runs every rule of a masking rule exception."""

    rules: list[MaskingRuleExceptionRule]

    def validate(self, item: MaskingRuleException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MaskingRuleException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_exception_validator() -> MaskingRuleExceptionValidator:
    return MaskingRuleExceptionValidator(
        rules=[MaskingRuleExceptionCodeLengthRule(max_length=64), MaskingRuleExceptionTitleLengthRule(max_length=80), MaskingRuleExceptionAllowedTitleRule(allowed=["adaptive", "strict"])],
    )


class MaskingRuleExceptionStore(Protocol):
    """Keeps masking rule exceptions by code."""

    def find(self, code: str) -> MaskingRuleException | None: ...

    def save(self, item: MaskingRuleException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleException]: ...


@dataclass
class MemoryMaskingRuleExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleException]
    order: list[str]

    def find(self, code: str) -> MaskingRuleException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleException) -> None:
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

    def list(self) -> list[MaskingRuleException]:
        out: list[MaskingRuleException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_exception_store() -> MaskingRuleExceptionStore:
    return MemoryMaskingRuleExceptionStore(items={}, order=[])


@dataclass
class CachedMaskingRuleExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleExceptionStore
    entries: dict[str, MaskingRuleException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleException]:
        return self.inner.list()


def new_cached_masking_rule_exception_store(
    inner: MemoryMaskingRuleExceptionStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleExceptionStore:
    return CachedMaskingRuleExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class MaskingRuleExceptionQuery:
    """Selects masking rule exceptions. Empty fields match all."""

    title: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleException) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleException]) -> list[MaskingRuleException]:
        matched: list[MaskingRuleException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_exceptions(
    store: MaskingRuleExceptionStore,
    query: MaskingRuleExceptionQuery,
) -> list[MaskingRuleException]:
    return query.apply(store.list())


@dataclass
class MaskingRuleExceptionView:
    """How screens and exports show a masking rule exception."""

    code: str
    title: str
    threshold_text: str
    archived: str
    sequence: str
    status_label: str


def to_masking_rule_exception_view(item: MaskingRuleException) -> MaskingRuleExceptionView:
    return MaskingRuleExceptionView(
        code=item.code,
        title=item.title,
        threshold_text=format(item.threshold, ".2f"),
        archived=f"{item.archived}",
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_masking_rule_exception_views(items: list[MaskingRuleException]) -> list[MaskingRuleExceptionView]:
    views: list[MaskingRuleExceptionView] = []
    for item in items:
        views.append(to_masking_rule_exception_view(item))
    return views


def sum_masking_rule_exception_view(view: MaskingRuleExceptionView) -> float:
    parsed_threshold = float(view.threshold_text)
    parsed_sequence = int(view.sequence)
    return parsed_threshold + float(parsed_sequence)


@dataclass
class MaskingRuleExceptionDesk:
    """Moves masking rule exceptions through their life cycle and keeps a journal of what it did."""

    store: MaskingRuleExceptionStore
    validator: MaskingRuleExceptionValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(MaskingRuleExceptionStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MaskingRuleExceptionStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_masking_rule_exception_desk(store: MaskingRuleExceptionStore, clock: Clock) -> MaskingRuleExceptionDesk:
    return MaskingRuleExceptionDesk(
        store=store,
        validator=default_masking_rule_exception_validator(),
        clock=clock,
        journal=[],
    )


def merge_masking_rule_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def masking_rule_exception_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_masking_rule_exception(score: float) -> str:
    """Names the band a masking rule exception score falls in."""
    if score < 35.8:
        return "ok"
    if score < 38.3:
        return "minimal"
    if score < 57.9:
        return "watch"
    if score < 63.1:
        return "elevated"
    return "medium"
