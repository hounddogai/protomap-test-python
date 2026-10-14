"""Rolling notebook windows: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class RollingNotebookWindowStatus(StrEnum):
    """Where a rolling notebook window is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingNotebookWindow:
    """One rolling notebook window, with what the planners need to act on it."""

    code: str
    label: str
    attributes: dict[str, str]
    archived: bool
    quantity: int
    status: RollingNotebookWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingNotebookWindowStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingNotebookWindowStatus) -> bool:
        match self.status:
            case RollingNotebookWindowStatus.PROPOSED:
                match next_:
                    case RollingNotebookWindowStatus.APPROVED | RollingNotebookWindowStatus.REJECTED:
                        return True
                return False
            case RollingNotebookWindowStatus.APPROVED:
                match next_:
                    case RollingNotebookWindowStatus.REJECTED:
                        return True
                return False
            case RollingNotebookWindowStatus.REJECTED:
                return next_ == RollingNotebookWindowStatus.WITHDRAWN
        return False

    def move_to(self, next_: RollingNotebookWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling notebook window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rolling notebook window'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> RollingNotebookWindow:
        return RollingNotebookWindow(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            archived=self.archived,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_notebook_window(code: str, label: str) -> RollingNotebookWindow:
    """Starts a rolling notebook window in status proposed."""
    return RollingNotebookWindow(
        code=code,
        label=label,
        attributes={},
        archived=False,
        quantity=0,
        status=RollingNotebookWindowStatus.PROPOSED,
    )


class RollingNotebookWindowRule(Protocol):
    """A rule a rolling notebook window must pass. Check returns its problems, or none."""

    def check(self, item: RollingNotebookWindow) -> list[str]: ...


@dataclass
class RollingNotebookWindowLabelLengthRule:
    max_length: int

    def check(self, item: RollingNotebookWindow) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingNotebookWindowCodeLengthRule:
    max_length: int

    def check(self, item: RollingNotebookWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingNotebookWindowCodePrefixRule:
    prefix: str

    def check(self, item: RollingNotebookWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingNotebookWindowRequiredLabelRule:
    message: str

    def check(self, item: RollingNotebookWindow) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingNotebookWindowValidator:
    """Runs every rule of a rolling notebook window."""

    rules: list[RollingNotebookWindowRule]

    def validate(self, item: RollingNotebookWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingNotebookWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingNotebookWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_notebook_window_validator() -> RollingNotebookWindowValidator:
    return RollingNotebookWindowValidator(
        rules=[RollingNotebookWindowLabelLengthRule(max_length=120), RollingNotebookWindowCodeLengthRule(max_length=80), RollingNotebookWindowCodePrefixRule(prefix="X"), RollingNotebookWindowRequiredLabelRule(message="rolling notebook window needs an entry")],
    )


class RollingNotebookWindowStore(Protocol):
    """Keeps rolling notebook windows by code."""

    def find(self, code: str) -> RollingNotebookWindow | None: ...

    def save(self, item: RollingNotebookWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingNotebookWindow]: ...


@dataclass
class MemoryRollingNotebookWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingNotebookWindow]
    order: list[str]

    def find(self, code: str) -> RollingNotebookWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingNotebookWindow) -> None:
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

    def list(self) -> list[RollingNotebookWindow]:
        out: list[RollingNotebookWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_notebook_window_store() -> RollingNotebookWindowStore:
    return MemoryRollingNotebookWindowStore(items={}, order=[])


@dataclass
class CachedRollingNotebookWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingNotebookWindowStore
    entries: dict[str, RollingNotebookWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingNotebookWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingNotebookWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingNotebookWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingNotebookWindow]:
        return self.inner.list()


def new_cached_rolling_notebook_window_store(
    inner: MemoryRollingNotebookWindowStore,
    ttl: int,
    clock: Clock,
) -> RollingNotebookWindowStore:
    return CachedRollingNotebookWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingNotebookWindowQuery:
    """Selects rolling notebook windows. Empty fields match all."""

    label: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingNotebookWindow) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingNotebookWindow]) -> list[RollingNotebookWindow]:
        matched: list[RollingNotebookWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_notebook_windows(
    store: RollingNotebookWindowStore,
    query: RollingNotebookWindowQuery,
) -> list[RollingNotebookWindow]:
    return query.apply(store.list())


@dataclass
class RollingNotebookWindowView:
    """How screens and exports show a rolling notebook window."""

    code: str
    label_text: str
    archived: str
    quantity: str
    status_label: str


def to_rolling_notebook_window_view(item: RollingNotebookWindow) -> RollingNotebookWindowView:
    return RollingNotebookWindowView(
        code=item.code,
        label_text=item.label,
        archived=f"{item.archived}",
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_notebook_window_views(items: list[RollingNotebookWindow]) -> list[RollingNotebookWindowView]:
    views: list[RollingNotebookWindowView] = []
    for item in items:
        views.append(to_rolling_notebook_window_view(item))
    return views


def sum_rolling_notebook_window_view(view: RollingNotebookWindowView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


@dataclass
class RollingNotebookWindowService:
    """Moves rolling notebook windows through their life cycle and keeps a journal of what it did."""

    store: RollingNotebookWindowStore
    validator: RollingNotebookWindowValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling notebook window {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingNotebookWindowStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling notebook window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingNotebookWindowStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_rolling_notebook_window_service(
    store: RollingNotebookWindowStore,
    clock: Clock,
) -> RollingNotebookWindowService:
    return RollingNotebookWindowService(
        store=store,
        validator=default_rolling_notebook_window_validator(),
        clock=clock,
        journal=[],
    )


def rolling_notebook_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83478.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83478.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_notebook_window_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_rolling_notebook_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
