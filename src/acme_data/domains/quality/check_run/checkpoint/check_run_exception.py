"""Check run exceptions: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class CheckRunExceptionStatus(StrEnum):
    """Where a check run exception is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CheckRunException:
    """A check run exception as the check run team keeps it."""

    code: str
    title: str
    margin: float
    country: str
    contact_email: str
    quantity: int
    status: CheckRunExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunExceptionStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CheckRunExceptionStatus) -> bool:
        match self.status:
            case CheckRunExceptionStatus.NEW:
                return next_ == CheckRunExceptionStatus.DONE
            case CheckRunExceptionStatus.QUEUED:
                return next_ == CheckRunExceptionStatus.DONE or next_ == CheckRunExceptionStatus.FAILED
            case CheckRunExceptionStatus.RUNNING:
                match next_:
                    case CheckRunExceptionStatus.DONE | CheckRunExceptionStatus.FAILED:
                        return True
                return False
            case CheckRunExceptionStatus.DONE:
                match next_:
                    case CheckRunExceptionStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CheckRunExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'check run exception'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.margin - float(self.quantity), 2)

    def copy(self) -> CheckRunException:
        return CheckRunException(
            code=self.code,
            title=self.title,
            margin=self.margin,
            country=self.country,
            contact_email=self.contact_email,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_check_run_exception(code: str, title: str) -> CheckRunException:
    """Starts a check run exception in status new."""
    return CheckRunException(
        code=code,
        title=title,
        margin=0.0,
        country="",
        contact_email="",
        quantity=0,
        status=CheckRunExceptionStatus.NEW,
    )


class CheckRunExceptionRule(Protocol):
    """A rule a check run exception must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunException) -> list[str]: ...


@dataclass
class CheckRunExceptionRequiredCountryRule:
    message: str

    def check(self, item: CheckRunException) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunExceptionRequiredTitleRule:
    message: str

    def check(self, item: CheckRunException) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunExceptionContactEmailLengthRule:
    max_length: int

    def check(self, item: CheckRunException) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunExceptionValidator:
    """Runs every rule of a check run exception."""

    rules: list[CheckRunExceptionRule]

    def validate(self, item: CheckRunException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CheckRunException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_exception_validator() -> CheckRunExceptionValidator:
    return CheckRunExceptionValidator(
        rules=[CheckRunExceptionRequiredCountryRule(message="check run exception needs this field"), CheckRunExceptionRequiredTitleRule(message="check run exception needs a value"), CheckRunExceptionContactEmailLengthRule(max_length=1000)],
    )


class CheckRunExceptionStore(Protocol):
    """Keeps check run exceptions by code."""

    def find(self, code: str) -> CheckRunException | None: ...

    def save(self, item: CheckRunException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunException]: ...


@dataclass
class MemoryCheckRunExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunException]
    order: list[str]

    def find(self, code: str) -> CheckRunException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunException) -> None:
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

    def list(self) -> list[CheckRunException]:
        out: list[CheckRunException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_exception_store() -> CheckRunExceptionStore:
    return MemoryCheckRunExceptionStore(items={}, order=[])


@dataclass
class CachedCheckRunExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunExceptionStore
    entries: dict[str, CheckRunException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunException]:
        return self.inner.list()


def new_cached_check_run_exception_store(
    inner: MemoryCheckRunExceptionStore,
    ttl: int,
    clock: Clock,
) -> CheckRunExceptionStore:
    return CachedCheckRunExceptionStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunExceptionQuery:
    """Selects check run exceptions. Empty fields match all."""

    country: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunException) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunException]) -> list[CheckRunException]:
        matched: list[CheckRunException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_exceptions(
    store: CheckRunExceptionStore,
    query: CheckRunExceptionQuery,
) -> list[CheckRunException]:
    return query.apply(store.list())


@dataclass
class CheckRunExceptionView:
    """How screens and exports show a check run exception."""

    code: str
    title: str
    margin_text: str
    country: str
    contact_email_text: str
    quantity: str
    status_label: str


def to_check_run_exception_view(item: CheckRunException) -> CheckRunExceptionView:
    return CheckRunExceptionView(
        code=item.code,
        title=item.title,
        margin_text=format(item.margin, ".2f"),
        country=truncate(item.country, 40),
        contact_email_text=item.contact_email,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_check_run_exception_views(items: list[CheckRunException]) -> list[CheckRunExceptionView]:
    views: list[CheckRunExceptionView] = []
    for item in items:
        views.append(to_check_run_exception_view(item))
    return views


def sum_check_run_exception_view(view: CheckRunExceptionView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_quantity = int(view.quantity)
    return parsed_margin + float(parsed_quantity)


@dataclass
class CheckRunExceptionWorkflow:
    """Moves check run exceptions through their life cycle and keeps a journal of what it did."""

    store: CheckRunExceptionStore
    validator: CheckRunExceptionValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(CheckRunExceptionStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CheckRunExceptionStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_check_run_exception_workflow(store: CheckRunExceptionStore, clock: Clock) -> CheckRunExceptionWorkflow:
    return CheckRunExceptionWorkflow(
        store=store,
        validator=default_check_run_exception_validator(),
        clock=clock,
        journal=[],
    )


def classify_check_run_exception(score: float) -> str:
    """Names the band a check run exception score falls in."""
    if score < 2.8:
        return "low"
    if score < 84.4:
        return "ok"
    if score < 85.9:
        return "high"
    if score < 99.8:
        return "minimal"
    return "elevated"


def merge_check_run_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
