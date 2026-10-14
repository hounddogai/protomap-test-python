"""Legacy check run overrides: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyCheckRunOverrideStatus(StrEnum):
    """Where a legacy check run override is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyCheckRunOverride:
    """The record of a legacy check run override and its current status."""

    code: str
    name: str
    duration_minutes: int
    revision: int
    maximum: float
    status: LegacyCheckRunOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCheckRunOverrideStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyCheckRunOverrideStatus) -> bool:
        match self.status:
            case LegacyCheckRunOverrideStatus.DRAFT:
                match next_:
                    case LegacyCheckRunOverrideStatus.CLOSED:
                        return True
                return False
            case LegacyCheckRunOverrideStatus.PENDING:
                return next_ == LegacyCheckRunOverrideStatus.ACTIVE or next_ == LegacyCheckRunOverrideStatus.CLOSED
            case LegacyCheckRunOverrideStatus.ACTIVE:
                return next_ == LegacyCheckRunOverrideStatus.SUSPENDED
            case LegacyCheckRunOverrideStatus.SUSPENDED:
                return next_ == LegacyCheckRunOverrideStatus.CLOSED
        return False

    def move_to(self, next_: LegacyCheckRunOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy check run override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_total(self) -> float:
        return round(float(self.duration_minutes) * float(self.revision), 2)

    def copy(self) -> LegacyCheckRunOverride:
        return LegacyCheckRunOverride(
            code=self.code,
            name=self.name,
            duration_minutes=self.duration_minutes,
            revision=self.revision,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_check_run_override(code: str, name: str) -> LegacyCheckRunOverride:
    """Starts a legacy check run override in status draft."""
    return LegacyCheckRunOverride(
        code=code,
        name=name,
        duration_minutes=0,
        revision=0,
        maximum=0.0,
        status=LegacyCheckRunOverrideStatus.DRAFT,
    )


class LegacyCheckRunOverrideRule(Protocol):
    """A rule a legacy check run override must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCheckRunOverride) -> list[str]: ...


@dataclass
class LegacyCheckRunOverrideCodePrefixRule:
    prefix: str

    def check(self, item: LegacyCheckRunOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyCheckRunOverrideMaximumRangeRule:
    min: float
    max: float

    def check(self, item: LegacyCheckRunOverride) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class LegacyCheckRunOverrideNameLengthRule:
    max_length: int

    def check(self, item: LegacyCheckRunOverride) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCheckRunOverrideCodeLengthRule:
    max_length: int

    def check(self, item: LegacyCheckRunOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCheckRunOverrideValidator:
    """Runs every rule of a legacy check run override."""

    rules: list[LegacyCheckRunOverrideRule]

    def validate(self, item: LegacyCheckRunOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyCheckRunOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCheckRunOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_check_run_override_validator() -> LegacyCheckRunOverrideValidator:
    return LegacyCheckRunOverrideValidator(
        rules=[LegacyCheckRunOverrideCodePrefixRule(prefix="ACM"), LegacyCheckRunOverrideMaximumRangeRule(min=3.3, max=3730.2), LegacyCheckRunOverrideNameLengthRule(max_length=80), LegacyCheckRunOverrideCodeLengthRule(max_length=16)],
    )


class LegacyCheckRunOverrideStore(Protocol):
    """Keeps legacy check run overrides by code."""

    def find(self, code: str) -> LegacyCheckRunOverride | None: ...

    def save(self, item: LegacyCheckRunOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyCheckRunOverride]: ...


@dataclass
class MemoryLegacyCheckRunOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyCheckRunOverride]
    order: list[str]

    def find(self, code: str) -> LegacyCheckRunOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyCheckRunOverride) -> None:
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

    def list(self) -> list[LegacyCheckRunOverride]:
        out: list[LegacyCheckRunOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_check_run_override_store() -> LegacyCheckRunOverrideStore:
    return MemoryLegacyCheckRunOverrideStore(items={}, order=[])


@dataclass
class CachedLegacyCheckRunOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyCheckRunOverrideStore
    entries: dict[str, LegacyCheckRunOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyCheckRunOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyCheckRunOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyCheckRunOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyCheckRunOverride]:
        return self.inner.list()


def new_cached_legacy_check_run_override_store(
    inner: MemoryLegacyCheckRunOverrideStore,
    ttl: int,
    clock: Clock,
) -> LegacyCheckRunOverrideStore:
    return CachedLegacyCheckRunOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyCheckRunOverrideQuery:
    """Selects legacy check run overrides. Empty fields match all."""

    name: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyCheckRunOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyCheckRunOverride]) -> list[LegacyCheckRunOverride]:
        matched: list[LegacyCheckRunOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_check_run_overrides(
    store: LegacyCheckRunOverrideStore,
    query: LegacyCheckRunOverrideQuery,
) -> list[LegacyCheckRunOverride]:
    return query.apply(store.list())


@dataclass
class LegacyCheckRunOverrideView:
    """How screens and exports show a legacy check run override."""

    code_text: str
    name: str
    duration_minutes: str
    revision: str
    maximum: str
    status_label: str


def to_legacy_check_run_override_view(item: LegacyCheckRunOverride) -> LegacyCheckRunOverrideView:
    return LegacyCheckRunOverrideView(
        code_text=item.code,
        name=item.name,
        duration_minutes=str(item.duration_minutes),
        revision=str(item.revision),
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_check_run_override_views(items: list[LegacyCheckRunOverride]) -> list[LegacyCheckRunOverrideView]:
    views: list[LegacyCheckRunOverrideView] = []
    for item in items:
        views.append(to_legacy_check_run_override_view(item))
    return views


def sum_legacy_check_run_override_view(view: LegacyCheckRunOverrideView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_revision = int(view.revision)
    parsed_maximum = float(view.maximum)
    return float(parsed_duration_minutes) + float(parsed_revision) + parsed_maximum


@dataclass
class LegacyCheckRunOverrideReport:
    """Totals of legacy check run overrides by name."""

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


def build_legacy_check_run_override_report(
    title: str,
    items: list[LegacyCheckRunOverride],
    clock: Clock,
) -> LegacyCheckRunOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return LegacyCheckRunOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_check_run_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74544.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74544.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_legacy_check_run_override_code(code: str) -> str:
    """Puts a legacy check run override code in its canonical LCRO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCRO-"):
        return clean
    return f"LCRO-{clean.replace(' ', '-')}"
