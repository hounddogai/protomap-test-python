"""Capped analysis drafts: the record, its validation rules, stores, views, and policies."""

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


class CappedAnalysisDraftStatus(StrEnum):
    """Where a capped analysis draft is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedAnalysisDraft:
    """A capped analysis draft. Its code is unique within a tenant."""

    code: str
    label: str
    rate: float
    starts_at: int
    country: str
    checksum: str
    phone: str
    attributes: dict[str, str]
    status: CappedAnalysisDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedAnalysisDraftStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedAnalysisDraftStatus) -> bool:
        match self.status:
            case CappedAnalysisDraftStatus.PROPOSED:
                return next_ == CappedAnalysisDraftStatus.REJECTED
            case CappedAnalysisDraftStatus.APPROVED:
                match next_:
                    case CappedAnalysisDraftStatus.REJECTED:
                        return True
                return False
            case CappedAnalysisDraftStatus.REJECTED:
                match next_:
                    case CappedAnalysisDraftStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CappedAnalysisDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped analysis draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_value(self) -> float:
        return round(self.rate * float(self.starts_at), 2)

    def copy(self) -> CappedAnalysisDraft:
        return CappedAnalysisDraft(
            code=self.code,
            label=self.label,
            rate=self.rate,
            starts_at=self.starts_at,
            country=self.country,
            checksum=self.checksum,
            phone=self.phone,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_capped_analysis_draft(code: str, label: str) -> CappedAnalysisDraft:
    """Starts a capped analysis draft in status proposed."""
    return CappedAnalysisDraft(
        code=code,
        label=label,
        rate=0.0,
        starts_at=0,
        country="",
        checksum="",
        phone="",
        attributes={},
        status=CappedAnalysisDraftStatus.PROPOSED,
    )


class CappedAnalysisDraftRule(Protocol):
    """A rule a capped analysis draft must pass. Check returns its problems, or none."""

    def check(self, item: CappedAnalysisDraft) -> list[str]: ...


@dataclass
class CappedAnalysisDraftRateRangeRule:
    min: float
    max: float

    def check(self, item: CappedAnalysisDraft) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class CappedAnalysisDraftStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedAnalysisDraft) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedAnalysisDraftRequiredCodeRule:
    message: str

    def check(self, item: CappedAnalysisDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedAnalysisDraftValidator:
    """Runs every rule of a capped analysis draft."""

    rules: list[CappedAnalysisDraftRule]

    def validate(self, item: CappedAnalysisDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedAnalysisDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedAnalysisDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_analysis_draft_validator() -> CappedAnalysisDraftValidator:
    return CappedAnalysisDraftValidator(
        rules=[CappedAnalysisDraftRateRangeRule(min=8.2, max=2529.2), CappedAnalysisDraftStartsAtRangeRule(min=80, max=120), CappedAnalysisDraftRequiredCodeRule(message="capped analysis draft needs this field")],
    )


class CappedAnalysisDraftStore(Protocol):
    """Keeps capped analysis drafts by code."""

    def find(self, code: str) -> CappedAnalysisDraft | None: ...

    def save(self, item: CappedAnalysisDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedAnalysisDraft]: ...


@dataclass
class MemoryCappedAnalysisDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedAnalysisDraft]
    order: list[str]

    def find(self, code: str) -> CappedAnalysisDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedAnalysisDraft) -> None:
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

    def list(self) -> list[CappedAnalysisDraft]:
        out: list[CappedAnalysisDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_analysis_draft_store() -> CappedAnalysisDraftStore:
    return MemoryCappedAnalysisDraftStore(items={}, order=[])


@dataclass
class CachedCappedAnalysisDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedAnalysisDraftStore
    entries: dict[str, CappedAnalysisDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedAnalysisDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedAnalysisDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedAnalysisDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedAnalysisDraft]:
        return self.inner.list()


def new_cached_capped_analysis_draft_store(
    inner: MemoryCappedAnalysisDraftStore,
    ttl: int,
    clock: Clock,
) -> CappedAnalysisDraftStore:
    return CachedCappedAnalysisDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedAnalysisDraftQuery:
    """Selects capped analysis drafts. Empty fields match all."""

    country: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedAnalysisDraft) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedAnalysisDraft]) -> list[CappedAnalysisDraft]:
        matched: list[CappedAnalysisDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_analysis_drafts(
    store: CappedAnalysisDraftStore,
    query: CappedAnalysisDraftQuery,
) -> list[CappedAnalysisDraft]:
    return query.apply(store.list())


@dataclass
class CappedAnalysisDraftView:
    """How screens and exports show a capped analysis draft."""

    code: str
    label: str
    rate_text: str
    starts_at: str
    country: str
    checksum_text: str
    phone: str
    status_label: str


def to_capped_analysis_draft_view(item: CappedAnalysisDraft) -> CappedAnalysisDraftView:
    return CappedAnalysisDraftView(
        code=truncate(item.code, 40),
        label=item.label,
        rate_text=format(item.rate, ".2f"),
        starts_at=str(item.starts_at),
        country=truncate(item.country, 40),
        checksum_text=truncate(item.checksum, 64),
        phone=truncate(item.phone, 80),
        status_label=f"{item.status}".upper(),
    )


def to_capped_analysis_draft_views(items: list[CappedAnalysisDraft]) -> list[CappedAnalysisDraftView]:
    views: list[CappedAnalysisDraftView] = []
    for item in items:
        views.append(to_capped_analysis_draft_view(item))
    return views


def sum_capped_analysis_draft_view(view: CappedAnalysisDraftView) -> float:
    parsed_rate = float(view.rate_text)
    parsed_starts_at = int(view.starts_at)
    return parsed_rate + float(parsed_starts_at)


def capped_analysis_draft_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_capped_analysis_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-analysis-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
