"""Certification baselines: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class CertificationBaselineStatus(StrEnum):
    """Where a certification baseline is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CertificationBaseline:
    """A certification baseline. Its code is unique within a tenant."""

    code: str
    name: str
    amount: float
    tags: list[str]
    checksum: str
    title: str
    threshold: float
    status: CertificationBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationBaselineStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CertificationBaselineStatus) -> bool:
        match self.status:
            case CertificationBaselineStatus.CREATED:
                return next_ == CertificationBaselineStatus.PUBLISHED
            case CertificationBaselineStatus.VALIDATED:
                match next_:
                    case CertificationBaselineStatus.PUBLISHED | CertificationBaselineStatus.RETIRED:
                        return True
                return False
            case CertificationBaselineStatus.PUBLISHED:
                match next_:
                    case CertificationBaselineStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_value(self) -> float:
        return round(self.threshold + self.amount, 2)

    def copy(self) -> CertificationBaseline:
        return CertificationBaseline(
            code=self.code,
            name=self.name,
            amount=self.amount,
            tags=self.tags,
            checksum=self.checksum,
            title=self.title,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_certification_baseline(code: str, name: str) -> CertificationBaseline:
    """Starts a certification baseline in status created."""
    return CertificationBaseline(
        code=code,
        name=name,
        amount=0.0,
        tags=[],
        checksum="",
        title="",
        threshold=0.0,
        status=CertificationBaselineStatus.CREATED,
    )


class CertificationBaselineRule(Protocol):
    """A rule a certification baseline must pass. Check returns its problems, or none."""

    def check(self, item: CertificationBaseline) -> list[str]: ...


@dataclass
class CertificationBaselineTitleLengthRule:
    max_length: int

    def check(self, item: CertificationBaseline) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationBaselineAmountRangeRule:
    min: float
    max: float

    def check(self, item: CertificationBaseline) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class CertificationBaselineCodePrefixRule:
    prefix: str

    def check(self, item: CertificationBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CertificationBaselineValidator:
    """Runs every rule of a certification baseline."""

    rules: list[CertificationBaselineRule]

    def validate(self, item: CertificationBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CertificationBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_baseline_validator() -> CertificationBaselineValidator:
    return CertificationBaselineValidator(
        rules=[CertificationBaselineTitleLengthRule(max_length=16), CertificationBaselineAmountRangeRule(min=3.4, max=225.4), CertificationBaselineCodePrefixRule(prefix="OPS")],
    )


class CertificationBaselineStore(Protocol):
    """Keeps certification baselines by code."""

    def find(self, code: str) -> CertificationBaseline | None: ...

    def save(self, item: CertificationBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationBaseline]: ...


@dataclass
class MemoryCertificationBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationBaseline]
    order: list[str]

    def find(self, code: str) -> CertificationBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationBaseline) -> None:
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

    def list(self) -> list[CertificationBaseline]:
        out: list[CertificationBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_baseline_store() -> CertificationBaselineStore:
    return MemoryCertificationBaselineStore(items={}, order=[])


@dataclass
class CachedCertificationBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationBaselineStore
    entries: dict[str, CertificationBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationBaseline]:
        return self.inner.list()


def new_cached_certification_baseline_store(
    inner: MemoryCertificationBaselineStore,
    ttl: int,
    clock: Clock,
) -> CertificationBaselineStore:
    return CachedCertificationBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationBaselineQuery:
    """Selects certification baselines. Empty fields match all."""

    name: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationBaseline) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationBaseline]) -> list[CertificationBaseline]:
        matched: list[CertificationBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_baselines(
    store: CertificationBaselineStore,
    query: CertificationBaselineQuery,
) -> list[CertificationBaseline]:
    return query.apply(store.list())


@dataclass
class CertificationBaselineView:
    """How screens and exports show a certification baseline."""

    code: str
    name: str
    amount: str
    checksum: str
    title: str
    threshold_text: str
    status_label: str


def to_certification_baseline_view(item: CertificationBaseline) -> CertificationBaselineView:
    return CertificationBaselineView(
        code=item.code,
        name=item.name,
        amount=format(item.amount, ".2f"),
        checksum=truncate(item.checksum, 120),
        title=truncate(item.title, 80),
        threshold_text=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_certification_baseline_views(items: list[CertificationBaseline]) -> list[CertificationBaselineView]:
    views: list[CertificationBaselineView] = []
    for item in items:
        views.append(to_certification_baseline_view(item))
    return views


def sum_certification_baseline_view(view: CertificationBaselineView) -> float:
    parsed_amount = float(view.amount)
    parsed_threshold = float(view.threshold_text)
    return parsed_amount + parsed_threshold


def certification_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17420.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17420.0:
            break
        spent += amount
        accepted += 1
    return accepted


def certification_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.79
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
