"""Default classification baselines: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DefaultClassificationBaselineStatus(StrEnum):
    """Where a default classification baseline is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultClassificationBaseline:
    """One default classification baseline, with what the planners need to act on it."""

    code: str
    label: str
    floor_value: float
    checksum: str
    sequence: int
    summary: str
    created_at: int
    ceiling: float
    window_days: int
    status: DefaultClassificationBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultClassificationBaselineStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultClassificationBaselineStatus) -> bool:
        match self.status:
            case DefaultClassificationBaselineStatus.DRAFT:
                return next_ == DefaultClassificationBaselineStatus.CLOSED
            case DefaultClassificationBaselineStatus.PENDING:
                match next_:
                    case DefaultClassificationBaselineStatus.SUSPENDED:
                        return True
                return False
            case DefaultClassificationBaselineStatus.ACTIVE:
                match next_:
                    case DefaultClassificationBaselineStatus.SUSPENDED:
                        return True
                return False
            case DefaultClassificationBaselineStatus.SUSPENDED:
                match next_:
                    case DefaultClassificationBaselineStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultClassificationBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default classification baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'default classification baseline'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.sequence) * self.ceiling, 2)

    def copy(self) -> DefaultClassificationBaseline:
        return DefaultClassificationBaseline(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            checksum=self.checksum,
            sequence=self.sequence,
            summary=self.summary,
            created_at=self.created_at,
            ceiling=self.ceiling,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_classification_baseline(code: str, label: str) -> DefaultClassificationBaseline:
    """Starts a default classification baseline in status draft."""
    return DefaultClassificationBaseline(
        code=code,
        label=label,
        floor_value=0.0,
        checksum="",
        sequence=0,
        summary="",
        created_at=0,
        ceiling=0.0,
        window_days=0,
        status=DefaultClassificationBaselineStatus.DRAFT,
    )


class DefaultClassificationBaselineRule(Protocol):
    """A rule a default classification baseline must pass. Check returns its problems, or none."""

    def check(self, item: DefaultClassificationBaseline) -> list[str]: ...


@dataclass
class DefaultClassificationBaselineCodeLengthRule:
    max_length: int

    def check(self, item: DefaultClassificationBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultClassificationBaselineSummaryLengthRule:
    max_length: int

    def check(self, item: DefaultClassificationBaseline) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultClassificationBaselineRequiredChecksumRule:
    message: str

    def check(self, item: DefaultClassificationBaseline) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultClassificationBaselineRequiredLabelRule:
    message: str

    def check(self, item: DefaultClassificationBaseline) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultClassificationBaselineValidator:
    """Runs every rule of a default classification baseline."""

    rules: list[DefaultClassificationBaselineRule]

    def validate(self, item: DefaultClassificationBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultClassificationBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultClassificationBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_classification_baseline_validator() -> DefaultClassificationBaselineValidator:
    return DefaultClassificationBaselineValidator(
        rules=[DefaultClassificationBaselineCodeLengthRule(max_length=3600), DefaultClassificationBaselineSummaryLengthRule(max_length=64), DefaultClassificationBaselineRequiredChecksumRule(message="default classification baseline needs a value"), DefaultClassificationBaselineRequiredLabelRule(message="default classification baseline needs this field")],
    )


class DefaultClassificationBaselineStore(Protocol):
    """Keeps default classification baselines by code."""

    def find(self, code: str) -> DefaultClassificationBaseline | None: ...

    def save(self, item: DefaultClassificationBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultClassificationBaseline]: ...


@dataclass
class MemoryDefaultClassificationBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultClassificationBaseline]
    order: list[str]

    def find(self, code: str) -> DefaultClassificationBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultClassificationBaseline) -> None:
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

    def list(self) -> list[DefaultClassificationBaseline]:
        out: list[DefaultClassificationBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_classification_baseline_store() -> DefaultClassificationBaselineStore:
    return MemoryDefaultClassificationBaselineStore(items={}, order=[])


@dataclass
class CachedDefaultClassificationBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultClassificationBaselineStore
    entries: dict[str, DefaultClassificationBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultClassificationBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultClassificationBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultClassificationBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultClassificationBaseline]:
        return self.inner.list()


def new_cached_default_classification_baseline_store(
    inner: MemoryDefaultClassificationBaselineStore,
    ttl: int,
    clock: Clock,
) -> DefaultClassificationBaselineStore:
    return CachedDefaultClassificationBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultClassificationBaselineQuery:
    """Selects default classification baselines. Empty fields match all."""

    label: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultClassificationBaseline) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultClassificationBaseline]) -> list[DefaultClassificationBaseline]:
        matched: list[DefaultClassificationBaseline] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_classification_baselines(
    store: DefaultClassificationBaselineStore,
    query: DefaultClassificationBaselineQuery,
) -> list[DefaultClassificationBaseline]:
    return query.apply(store.list())


@dataclass
class DefaultClassificationBaselineView:
    """How screens and exports show a default classification baseline."""

    code: str
    label_text: str
    floor_value: str
    checksum: str
    sequence: str
    summary: str
    created_at: str
    ceiling: str
    window_days: str
    status_label: str


def to_default_classification_baseline_view(
    item: DefaultClassificationBaseline,
) -> DefaultClassificationBaselineView:
    return DefaultClassificationBaselineView(
        code=item.code,
        label_text=item.label,
        floor_value=format(item.floor_value, ".2f"),
        checksum=item.checksum,
        sequence=str(item.sequence),
        summary=truncate(item.summary, 80),
        created_at=str(item.created_at),
        ceiling=format(item.ceiling, ".2f"),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_default_classification_baseline_views(
    items: list[DefaultClassificationBaseline],
) -> list[DefaultClassificationBaselineView]:
    views: list[DefaultClassificationBaselineView] = []
    for item in items:
        views.append(to_default_classification_baseline_view(item))
    return views


def sum_default_classification_baseline_view(view: DefaultClassificationBaselineView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_sequence = int(view.sequence)
    parsed_created_at = int(view.created_at)
    return parsed_floor_value + float(parsed_sequence) + float(parsed_created_at)


@dataclass
class DefaultClassificationBaselineDesk:
    """Moves default classification baselines through their life cycle and keeps a journal of what it did."""

    store: DefaultClassificationBaselineStore
    validator: DefaultClassificationBaselineValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default classification baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultClassificationBaselineStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default classification baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultClassificationBaselineStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_default_classification_baseline_desk(
    store: DefaultClassificationBaselineStore,
    clock: Clock,
) -> DefaultClassificationBaselineDesk:
    return DefaultClassificationBaselineDesk(
        store=store,
        validator=default_default_classification_baseline_validator(),
        clock=clock,
        journal=[],
    )


def default_classification_baseline_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_default_classification_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-classification-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_default_classification_baseline(score: float) -> str:
    """Names the band a default classification baseline score falls in."""
    if score < 38.0:
        return "medium"
    if score < 93.5:
        return "low"
    return "minimal"


def normalize_default_classification_baseline_code(code: str) -> str:
    """Puts a default classification baseline code in its canonical DCB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DCB-"):
        return clean
    return f"DCB-{clean.replace(' ', '-')}"
