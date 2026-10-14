"""Manual purpose exceptions: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualPurposeExceptionStatus(StrEnum):
    """Where a manual purpose exception is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualPurposeException:
    """The record of a manual purpose exception and its current status."""

    code: str
    name: str
    visible: bool
    locale: str
    owner_id: str
    discount: float
    created_at: int
    floor_value: float
    summary: str
    status: ManualPurposeExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualPurposeExceptionStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualPurposeExceptionStatus) -> bool:
        match self.status:
            case ManualPurposeExceptionStatus.NEW:
                return next_ == ManualPurposeExceptionStatus.QUEUED or next_ == ManualPurposeExceptionStatus.DONE
            case ManualPurposeExceptionStatus.QUEUED:
                return next_ == ManualPurposeExceptionStatus.DONE or next_ == ManualPurposeExceptionStatus.FAILED
            case ManualPurposeExceptionStatus.RUNNING:
                match next_:
                    case ManualPurposeExceptionStatus.DONE | ManualPurposeExceptionStatus.FAILED:
                        return True
                return False
            case ManualPurposeExceptionStatus.DONE:
                match next_:
                    case ManualPurposeExceptionStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualPurposeExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual purpose exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_value(self) -> float:
        return round(self.discount + self.floor_value, 2)

    def copy(self) -> ManualPurposeException:
        return ManualPurposeException(
            code=self.code,
            name=self.name,
            visible=self.visible,
            locale=self.locale,
            owner_id=self.owner_id,
            discount=self.discount,
            created_at=self.created_at,
            floor_value=self.floor_value,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_manual_purpose_exception(code: str, name: str) -> ManualPurposeException:
    """Starts a manual purpose exception in status new."""
    return ManualPurposeException(
        code=code,
        name=name,
        visible=False,
        locale="",
        owner_id="",
        discount=0.0,
        created_at=0,
        floor_value=0.0,
        summary="",
        status=ManualPurposeExceptionStatus.NEW,
    )


class ManualPurposeExceptionRule(Protocol):
    """A rule a manual purpose exception must pass. Check returns its problems, or none."""

    def check(self, item: ManualPurposeException) -> list[str]: ...


@dataclass
class ManualPurposeExceptionRequiredNameRule:
    message: str

    def check(self, item: ManualPurposeException) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualPurposeExceptionNameLengthRule:
    max_length: int

    def check(self, item: ManualPurposeException) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualPurposeExceptionDiscountRangeRule:
    min: float
    max: float

    def check(self, item: ManualPurposeException) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualPurposeExceptionValidator:
    """Runs every rule of a manual purpose exception."""

    rules: list[ManualPurposeExceptionRule]

    def validate(self, item: ManualPurposeException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualPurposeException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualPurposeException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_purpose_exception_validator() -> ManualPurposeExceptionValidator:
    return ManualPurposeExceptionValidator(
        rules=[ManualPurposeExceptionRequiredNameRule(message="manual purpose exception needs a value"), ManualPurposeExceptionNameLengthRule(max_length=3600), ManualPurposeExceptionDiscountRangeRule(min=9.6, max=396.2)],
    )


class ManualPurposeExceptionStore(Protocol):
    """Keeps manual purpose exceptions by code."""

    def find(self, code: str) -> ManualPurposeException | None: ...

    def save(self, item: ManualPurposeException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualPurposeException]: ...


@dataclass
class MemoryManualPurposeExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualPurposeException]
    order: list[str]

    def find(self, code: str) -> ManualPurposeException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualPurposeException) -> None:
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

    def list(self) -> list[ManualPurposeException]:
        out: list[ManualPurposeException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_purpose_exception_store() -> ManualPurposeExceptionStore:
    return MemoryManualPurposeExceptionStore(items={}, order=[])


@dataclass
class CachedManualPurposeExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualPurposeExceptionStore
    entries: dict[str, ManualPurposeException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualPurposeException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualPurposeException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualPurposeException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualPurposeException]:
        return self.inner.list()


def new_cached_manual_purpose_exception_store(
    inner: MemoryManualPurposeExceptionStore,
    ttl: int,
    clock: Clock,
) -> ManualPurposeExceptionStore:
    return CachedManualPurposeExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualPurposeExceptionQuery:
    """Selects manual purpose exceptions. Empty fields match all."""

    locale: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualPurposeException) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualPurposeException]) -> list[ManualPurposeException]:
        matched: list[ManualPurposeException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_purpose_exceptions(
    store: ManualPurposeExceptionStore,
    query: ManualPurposeExceptionQuery,
) -> list[ManualPurposeException]:
    return query.apply(store.list())


@dataclass
class ManualPurposeExceptionView:
    """How screens and exports show a manual purpose exception."""

    code_text: str
    name: str
    visible: str
    locale: str
    owner_id: str
    discount: str
    created_at: str
    floor_value_text: str
    summary: str
    status_label: str


def to_manual_purpose_exception_view(item: ManualPurposeException) -> ManualPurposeExceptionView:
    return ManualPurposeExceptionView(
        code_text=item.code,
        name=truncate(item.name, 80),
        visible=f"{item.visible}",
        locale=item.locale,
        owner_id=truncate(item.owner_id, 120),
        discount=format(item.discount, ".2f"),
        created_at=str(item.created_at),
        floor_value_text=format(item.floor_value, ".2f"),
        summary=truncate(item.summary, 80),
        status_label=f"{item.status}".upper(),
    )


def to_manual_purpose_exception_views(items: list[ManualPurposeException]) -> list[ManualPurposeExceptionView]:
    views: list[ManualPurposeExceptionView] = []
    for item in items:
        views.append(to_manual_purpose_exception_view(item))
    return views


def sum_manual_purpose_exception_view(view: ManualPurposeExceptionView) -> float:
    parsed_discount = float(view.discount)
    parsed_created_at = int(view.created_at)
    parsed_floor_value = float(view.floor_value_text)
    return parsed_discount + float(parsed_created_at) + parsed_floor_value


@dataclass
class ManualPurposeExceptionReport:
    """Totals of manual purpose exceptions by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_manual_purpose_exception_report(
    title: str,
    items: list[ManualPurposeException],
    clock: Clock,
) -> ManualPurposeExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualPurposeExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualPurposeExceptionDesk:
    """Moves manual purpose exceptions through their life cycle and keeps a journal of what it did."""

    store: ManualPurposeExceptionStore
    validator: ManualPurposeExceptionValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual purpose exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualPurposeExceptionStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual purpose exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualPurposeExceptionStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_purpose_exception_desk(
    store: ManualPurposeExceptionStore,
    clock: Clock,
) -> ManualPurposeExceptionDesk:
    return ManualPurposeExceptionDesk(
        store=store,
        validator=default_manual_purpose_exception_validator(),
        clock=clock,
        journal=[],
    )


def manual_purpose_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def manual_purpose_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.66
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_purpose_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50192.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50192.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_purpose_exception_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
