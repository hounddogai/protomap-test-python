"""Domain scores: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DomainScoreStatus(StrEnum):
    """Where a domain score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DomainScore:
    """A domain score. Its code is unique within a tenant."""

    code: str
    label: str
    cost: float
    description: str
    starts_at: int
    owner_id: str
    title: str
    timezone: str
    drift: float
    status: DomainScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DomainScoreStatus) -> bool:
        match self.status:
            case DomainScoreStatus.IDLE:
                return next_ == DomainScoreStatus.WARMING
            case DomainScoreStatus.WARMING:
                match next_:
                    case DomainScoreStatus.STOPPED:
                        return True
                return False
            case DomainScoreStatus.READY:
                match next_:
                    case DomainScoreStatus.DRAINING | DomainScoreStatus.STOPPED:
                        return True
                return False
            case DomainScoreStatus.DRAINING:
                match next_:
                    case DomainScoreStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DomainScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'domain score'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.cost * float(self.starts_at), 2)

    def copy(self) -> DomainScore:
        return DomainScore(
            code=self.code,
            label=self.label,
            cost=self.cost,
            description=self.description,
            starts_at=self.starts_at,
            owner_id=self.owner_id,
            title=self.title,
            timezone=self.timezone,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_domain_score(code: str, label: str) -> DomainScore:
    """Starts a domain score in status idle."""
    return DomainScore(
        code=code,
        label=label,
        cost=0.0,
        description="",
        starts_at=0,
        owner_id="",
        title="",
        timezone="",
        drift=0.0,
        status=DomainScoreStatus.IDLE,
    )


class DomainScoreRule(Protocol):
    """A rule a domain score must pass. Check returns its problems, or none."""

    def check(self, item: DomainScore) -> list[str]: ...


@dataclass
class DomainScoreCodePrefixRule:
    prefix: str

    def check(self, item: DomainScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DomainScoreAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: DomainScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is unknown"]
        return []


@dataclass
class DomainScoreRequiredOwnerIdRule:
    message: str

    def check(self, item: DomainScore) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainScoreRequiredCodeRule:
    message: str

    def check(self, item: DomainScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainScoreDescriptionLengthRule:
    max_length: int

    def check(self, item: DomainScore) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainScoreValidator:
    """Runs every rule of a domain score."""

    rules: list[DomainScoreRule]

    def validate(self, item: DomainScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DomainScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_score_validator() -> DomainScoreValidator:
    return DomainScoreValidator(
        rules=[DomainScoreCodePrefixRule(prefix="ACM"), DomainScoreAllowedTimezoneRule(allowed=["batched", "capped", "adaptive"]), DomainScoreRequiredOwnerIdRule(message="domain score needs an entry"), DomainScoreRequiredCodeRule(message="domain score needs this field"), DomainScoreDescriptionLengthRule(max_length=120)],
    )


class DomainScoreStore(Protocol):
    """Keeps domain scores by code."""

    def find(self, code: str) -> DomainScore | None: ...

    def save(self, item: DomainScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainScore]: ...


@dataclass
class MemoryDomainScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainScore]
    order: list[str]

    def find(self, code: str) -> DomainScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainScore) -> None:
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

    def list(self) -> list[DomainScore]:
        out: list[DomainScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_score_store() -> DomainScoreStore:
    return MemoryDomainScoreStore(items={}, order=[])


@dataclass
class CachedDomainScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainScoreStore
    entries: dict[str, DomainScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainScore]:
        return self.inner.list()


def new_cached_domain_score_store(inner: MemoryDomainScoreStore, ttl: int, clock: Clock) -> DomainScoreStore:
    return CachedDomainScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainScoreQuery:
    """Selects domain scores. Empty fields match all."""

    label: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: DomainScore) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainScore]) -> list[DomainScore]:
        matched: list[DomainScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_scores(store: DomainScoreStore, query: DomainScoreQuery) -> list[DomainScore]:
    return query.apply(store.list())


@dataclass
class DomainScoreView:
    """How screens and exports show a domain score."""

    code: str
    label_text: str
    cost: str
    description: str
    starts_at: str
    owner_id: str
    title: str
    timezone: str
    drift_text: str
    status_label: str


def to_domain_score_view(item: DomainScore) -> DomainScoreView:
    return DomainScoreView(
        code=item.code,
        label_text=item.label,
        cost=format(item.cost, ".2f"),
        description=item.description,
        starts_at=str(item.starts_at),
        owner_id=truncate(item.owner_id, 80),
        title=item.title,
        timezone=truncate(item.timezone, 40),
        drift_text=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_domain_score_views(items: list[DomainScore]) -> list[DomainScoreView]:
    views: list[DomainScoreView] = []
    for item in items:
        views.append(to_domain_score_view(item))
    return views


def sum_domain_score_view(view: DomainScoreView) -> float:
    parsed_cost = float(view.cost)
    parsed_starts_at = int(view.starts_at)
    parsed_drift = float(view.drift_text)
    return parsed_cost + float(parsed_starts_at) + parsed_drift


@dataclass
class DomainScoreReport:
    """Totals of domain scores by label."""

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


def build_domain_score_report(title: str, items: list[DomainScore], clock: Clock) -> DomainScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return DomainScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DomainScoreCoordinator:
    """Moves domain scores through their life cycle and keeps a journal of what it did."""

    store: DomainScoreStore
    validator: DomainScoreValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain score {code} not found")
        self.validator.require_valid(item)
        item.move_to(DomainScoreStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DomainScoreStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_domain_score_coordinator(store: DomainScoreStore, clock: Clock) -> DomainScoreCoordinator:
    return DomainScoreCoordinator(store=store, validator=default_domain_score_validator(), clock=clock, journal=[])


def normalize_domain_score_code(code: str) -> str:
    """Puts a domain score code in its canonical DS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DS-"):
        return clean
    return f"DS-{clean.replace(' ', '-')}"


def merge_domain_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
