"""Dead letter exceptions: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DeadLetterExceptionStatus(StrEnum):
    """Where a dead letter exception is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DeadLetterException:
    """A dead letter exception. Its code is unique within a tenant."""

    code: str
    name: str
    budget: float
    maximum: float
    model_id: str
    status: DeadLetterExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterExceptionStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterExceptionStatus) -> bool:
        match self.status:
            case DeadLetterExceptionStatus.CREATED:
                return next_ == DeadLetterExceptionStatus.RETIRED
            case DeadLetterExceptionStatus.VALIDATED:
                return next_ == DeadLetterExceptionStatus.PUBLISHED
            case DeadLetterExceptionStatus.PUBLISHED:
                return next_ == DeadLetterExceptionStatus.RETIRED
        return False

    def move_to(self, next_: DeadLetterExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_value(self) -> float:
        return round(self.maximum - self.budget, 2)

    def copy(self) -> DeadLetterException:
        return DeadLetterException(
            code=self.code,
            name=self.name,
            budget=self.budget,
            maximum=self.maximum,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_dead_letter_exception(code: str, name: str) -> DeadLetterException:
    """Starts a dead letter exception in status created."""
    return DeadLetterException(
        code=code,
        name=name,
        budget=0.0,
        maximum=0.0,
        model_id="",
        status=DeadLetterExceptionStatus.CREATED,
    )


class DeadLetterExceptionRule(Protocol):
    """A rule a dead letter exception must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterException) -> list[str]: ...


@dataclass
class DeadLetterExceptionNameLengthRule:
    max_length: int

    def check(self, item: DeadLetterException) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterExceptionCodeLengthRule:
    max_length: int

    def check(self, item: DeadLetterException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterExceptionRequiredModelIdRule:
    message: str

    def check(self, item: DeadLetterException) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterExceptionBudgetRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterException) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeadLetterExceptionAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: DeadLetterException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is not allowed"]
        return []


@dataclass
class DeadLetterExceptionValidator:
    """Runs every rule of a dead letter exception."""

    rules: list[DeadLetterExceptionRule]

    def validate(self, item: DeadLetterException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeadLetterException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_exception_validator() -> DeadLetterExceptionValidator:
    return DeadLetterExceptionValidator(
        rules=[DeadLetterExceptionNameLengthRule(max_length=86400), DeadLetterExceptionCodeLengthRule(max_length=3600), DeadLetterExceptionRequiredModelIdRule(message="dead letter exception needs a value"), DeadLetterExceptionBudgetRangeRule(min=7.2, max=120.4), DeadLetterExceptionAllowedModelIdRule(allowed=["primary"])],
    )


class DeadLetterExceptionStore(Protocol):
    """Keeps dead letter exceptions by code."""

    def find(self, code: str) -> DeadLetterException | None: ...

    def save(self, item: DeadLetterException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterException]: ...


@dataclass
class MemoryDeadLetterExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterException]
    order: list[str]

    def find(self, code: str) -> DeadLetterException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterException) -> None:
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

    def list(self) -> list[DeadLetterException]:
        out: list[DeadLetterException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_exception_store() -> DeadLetterExceptionStore:
    return MemoryDeadLetterExceptionStore(items={}, order=[])


@dataclass
class CachedDeadLetterExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterExceptionStore
    entries: dict[str, DeadLetterException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterException]:
        return self.inner.list()


def new_cached_dead_letter_exception_store(
    inner: MemoryDeadLetterExceptionStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterExceptionStore:
    return CachedDeadLetterExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeadLetterExceptionQuery:
    """Selects dead letter exceptions. Empty fields match all."""

    name: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterException) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterException]) -> list[DeadLetterException]:
        matched: list[DeadLetterException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_exceptions(
    store: DeadLetterExceptionStore,
    query: DeadLetterExceptionQuery,
) -> list[DeadLetterException]:
    return query.apply(store.list())


@dataclass
class DeadLetterExceptionView:
    """How screens and exports show a dead letter exception."""

    code: str
    name: str
    budget: str
    maximum_text: str
    model_id: str
    status_label: str


def to_dead_letter_exception_view(item: DeadLetterException) -> DeadLetterExceptionView:
    return DeadLetterExceptionView(
        code=truncate(item.code, 64),
        name=item.name,
        budget=format(item.budget, ".2f"),
        maximum_text=format(item.maximum, ".2f"),
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_exception_views(items: list[DeadLetterException]) -> list[DeadLetterExceptionView]:
    views: list[DeadLetterExceptionView] = []
    for item in items:
        views.append(to_dead_letter_exception_view(item))
    return views


def sum_dead_letter_exception_view(view: DeadLetterExceptionView) -> float:
    parsed_budget = float(view.budget)
    parsed_maximum = float(view.maximum_text)
    return parsed_budget + parsed_maximum


@dataclass
class DeadLetterExceptionReport:
    """Totals of dead letter exceptions by name."""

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


def build_dead_letter_exception_report(
    title: str,
    items: list[DeadLetterException],
    clock: Clock,
) -> DeadLetterExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return DeadLetterExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DeadLetterExceptionDesk:
    """Moves dead letter exceptions through their life cycle and keeps a journal of what it did."""

    store: DeadLetterExceptionStore
    validator: DeadLetterExceptionValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeadLetterExceptionStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeadLetterExceptionStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_dead_letter_exception_desk(store: DeadLetterExceptionStore, clock: Clock) -> DeadLetterExceptionDesk:
    return DeadLetterExceptionDesk(
        store=store,
        validator=default_dead_letter_exception_validator(),
        clock=clock,
        journal=[],
    )


def probe_dead_letter_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dead-letter-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_dead_letter_exception_code(code: str) -> str:
    """Puts a dead letter exception code in its canonical DLE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DLE-"):
        return clean
    return f"DLE-{clean.replace(' ', '-')}"
