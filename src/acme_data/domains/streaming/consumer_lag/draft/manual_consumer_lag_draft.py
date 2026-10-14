"""Manual consumer lag drafts: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualConsumerLagDraftStatus(StrEnum):
    """Where a manual consumer lag draft is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualConsumerLagDraft:
    """The record of a manual consumer lag draft and its current status."""

    code: str
    label: str
    currency: str
    visible: bool
    score: float
    feature_name: str
    status: ManualConsumerLagDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualConsumerLagDraftStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualConsumerLagDraftStatus) -> bool:
        match self.status:
            case ManualConsumerLagDraftStatus.DRAFT:
                return next_ == ManualConsumerLagDraftStatus.SUSPENDED
            case ManualConsumerLagDraftStatus.PENDING:
                return next_ == ManualConsumerLagDraftStatus.SUSPENDED or next_ == ManualConsumerLagDraftStatus.CLOSED
            case ManualConsumerLagDraftStatus.ACTIVE:
                match next_:
                    case ManualConsumerLagDraftStatus.SUSPENDED:
                        return True
                return False
            case ManualConsumerLagDraftStatus.SUSPENDED:
                match next_:
                    case ManualConsumerLagDraftStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualConsumerLagDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual consumer lag draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'manual consumer lag draft'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> ManualConsumerLagDraft:
        return ManualConsumerLagDraft(
            code=self.code,
            label=self.label,
            currency=self.currency,
            visible=self.visible,
            score=self.score,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_consumer_lag_draft(code: str, label: str) -> ManualConsumerLagDraft:
    """Starts a manual consumer lag draft in status draft."""
    return ManualConsumerLagDraft(
        code=code,
        label=label,
        currency="",
        visible=False,
        score=0.0,
        feature_name="",
        status=ManualConsumerLagDraftStatus.DRAFT,
    )


class ManualConsumerLagDraftRule(Protocol):
    """A rule a manual consumer lag draft must pass. Check returns its problems, or none."""

    def check(self, item: ManualConsumerLagDraft) -> list[str]: ...


@dataclass
class ManualConsumerLagDraftCodeLengthRule:
    max_length: int

    def check(self, item: ManualConsumerLagDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualConsumerLagDraftVisibleGuardRule:
    limit: float

    def check(self, item: ManualConsumerLagDraft) -> list[str]:
        if item.visible and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while visible"]
        return []


@dataclass
class ManualConsumerLagDraftAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: ManualConsumerLagDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is below minimum"]
        return []


@dataclass
class ManualConsumerLagDraftCodePrefixRule:
    prefix: str

    def check(self, item: ManualConsumerLagDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualConsumerLagDraftValidator:
    """Runs every rule of a manual consumer lag draft."""

    rules: list[ManualConsumerLagDraftRule]

    def validate(self, item: ManualConsumerLagDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualConsumerLagDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualConsumerLagDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_consumer_lag_draft_validator() -> ManualConsumerLagDraftValidator:
    return ManualConsumerLagDraftValidator(
        rules=[ManualConsumerLagDraftCodeLengthRule(max_length=86400), ManualConsumerLagDraftVisibleGuardRule(limit=2.5), ManualConsumerLagDraftAllowedCurrencyRule(allowed=["strict"]), ManualConsumerLagDraftCodePrefixRule(prefix="X")],
    )


class ManualConsumerLagDraftStore(Protocol):
    """Keeps manual consumer lag drafts by code."""

    def find(self, code: str) -> ManualConsumerLagDraft | None: ...

    def save(self, item: ManualConsumerLagDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualConsumerLagDraft]: ...


@dataclass
class MemoryManualConsumerLagDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualConsumerLagDraft]
    order: list[str]

    def find(self, code: str) -> ManualConsumerLagDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualConsumerLagDraft) -> None:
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

    def list(self) -> list[ManualConsumerLagDraft]:
        out: list[ManualConsumerLagDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_consumer_lag_draft_store() -> ManualConsumerLagDraftStore:
    return MemoryManualConsumerLagDraftStore(items={}, order=[])


@dataclass
class CachedManualConsumerLagDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualConsumerLagDraftStore
    entries: dict[str, ManualConsumerLagDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualConsumerLagDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualConsumerLagDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualConsumerLagDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualConsumerLagDraft]:
        return self.inner.list()


def new_cached_manual_consumer_lag_draft_store(
    inner: MemoryManualConsumerLagDraftStore,
    ttl: int,
    clock: Clock,
) -> ManualConsumerLagDraftStore:
    return CachedManualConsumerLagDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualConsumerLagDraftQuery:
    """Selects manual consumer lag drafts. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualConsumerLagDraft) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualConsumerLagDraft]) -> list[ManualConsumerLagDraft]:
        matched: list[ManualConsumerLagDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_consumer_lag_drafts(
    store: ManualConsumerLagDraftStore,
    query: ManualConsumerLagDraftQuery,
) -> list[ManualConsumerLagDraft]:
    return query.apply(store.list())


@dataclass
class ManualConsumerLagDraftReport:
    """Totals of manual consumer lag drafts by label."""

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


def build_manual_consumer_lag_draft_report(
    title: str,
    items: list[ManualConsumerLagDraft],
    clock: Clock,
) -> ManualConsumerLagDraftReport:
    groups: dict[str, list[ManualConsumerLagDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualConsumerLagDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ManualConsumerLagDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualConsumerLagDraftService:
    """Moves manual consumer lag drafts through their life cycle and keeps a journal of what it did."""

    store: ManualConsumerLagDraftStore
    validator: ManualConsumerLagDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual consumer lag draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualConsumerLagDraftStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual consumer lag draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualConsumerLagDraftStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_manual_consumer_lag_draft_service(
    store: ManualConsumerLagDraftStore,
    clock: Clock,
) -> ManualConsumerLagDraftService:
    return ManualConsumerLagDraftService(
        store=store,
        validator=default_manual_consumer_lag_draft_validator(),
        clock=clock,
        journal=[],
    )


def normalize_manual_consumer_lag_draft_code(code: str) -> str:
    """Puts a manual consumer lag draft code in its canonical MCLD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MCLD-"):
        return clean
    return f"MCLD-{clean.replace(' ', '-')}"


def manual_consumer_lag_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94177.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94177.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_manual_consumer_lag_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
