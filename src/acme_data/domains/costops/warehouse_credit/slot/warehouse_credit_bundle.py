"""Warehouse credit bundles: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class WarehouseCreditBundleStatus(StrEnum):
    """Where a warehouse credit bundle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WarehouseCreditBundle:
    """A warehouse credit bundle as the warehouse credit team keeps it."""

    code: str
    title: str
    visible: bool
    approved: bool
    freshness_hours: int
    status: WarehouseCreditBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditBundleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditBundleStatus) -> bool:
        match self.status:
            case WarehouseCreditBundleStatus.CREATED:
                return next_ == WarehouseCreditBundleStatus.PUBLISHED
            case WarehouseCreditBundleStatus.VALIDATED:
                return next_ == WarehouseCreditBundleStatus.PUBLISHED or next_ == WarehouseCreditBundleStatus.RETIRED
            case WarehouseCreditBundleStatus.PUBLISHED:
                match next_:
                    case WarehouseCreditBundleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WarehouseCreditBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.freshness_hours)

    def copy(self) -> WarehouseCreditBundle:
        return WarehouseCreditBundle(
            code=self.code,
            title=self.title,
            visible=self.visible,
            approved=self.approved,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_warehouse_credit_bundle(code: str, title: str) -> WarehouseCreditBundle:
    """Starts a warehouse credit bundle in status created."""
    return WarehouseCreditBundle(
        code=code,
        title=title,
        visible=False,
        approved=False,
        freshness_hours=0,
        status=WarehouseCreditBundleStatus.CREATED,
    )


class WarehouseCreditBundleRule(Protocol):
    """A rule a warehouse credit bundle must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditBundle) -> list[str]: ...


@dataclass
class WarehouseCreditBundleFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: WarehouseCreditBundle) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditBundleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: WarehouseCreditBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class WarehouseCreditBundleCodePrefixRule:
    prefix: str

    def check(self, item: WarehouseCreditBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WarehouseCreditBundleCodeLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditBundleValidator:
    """Runs every rule of a warehouse credit bundle."""

    rules: list[WarehouseCreditBundleRule]

    def validate(self, item: WarehouseCreditBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WarehouseCreditBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_bundle_validator() -> WarehouseCreditBundleValidator:
    return WarehouseCreditBundleValidator(
        rules=[WarehouseCreditBundleFreshnessHoursRangeRule(min=120, max=86400), WarehouseCreditBundleAllowedCodeRule(allowed=["tiered", "adaptive", "weighted"]), WarehouseCreditBundleCodePrefixRule(prefix="X"), WarehouseCreditBundleCodeLengthRule(max_length=255)],
    )


class WarehouseCreditBundleStore(Protocol):
    """Keeps warehouse credit bundles by code."""

    def find(self, code: str) -> WarehouseCreditBundle | None: ...

    def save(self, item: WarehouseCreditBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditBundle]: ...


@dataclass
class MemoryWarehouseCreditBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditBundle]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditBundle) -> None:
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

    def list(self) -> list[WarehouseCreditBundle]:
        out: list[WarehouseCreditBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_bundle_store() -> WarehouseCreditBundleStore:
    return MemoryWarehouseCreditBundleStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditBundleStore
    entries: dict[str, WarehouseCreditBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditBundle]:
        return self.inner.list()


def new_cached_warehouse_credit_bundle_store(
    inner: MemoryWarehouseCreditBundleStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditBundleStore:
    return CachedWarehouseCreditBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditBundleQuery:
    """Selects warehouse credit bundles. Empty fields match all."""

    title: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditBundle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditBundle]) -> list[WarehouseCreditBundle]:
        matched: list[WarehouseCreditBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_bundles(
    store: WarehouseCreditBundleStore,
    query: WarehouseCreditBundleQuery,
) -> list[WarehouseCreditBundle]:
    return query.apply(store.list())


@dataclass
class WarehouseCreditBundleView:
    """How screens and exports show a warehouse credit bundle."""

    code: str
    title: str
    visible: str
    approved: str
    freshness_hours: str
    status_label: str


def to_warehouse_credit_bundle_view(item: WarehouseCreditBundle) -> WarehouseCreditBundleView:
    return WarehouseCreditBundleView(
        code=item.code,
        title=item.title,
        visible=f"{item.visible}",
        approved=f"{item.approved}",
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_warehouse_credit_bundle_views(items: list[WarehouseCreditBundle]) -> list[WarehouseCreditBundleView]:
    views: list[WarehouseCreditBundleView] = []
    for item in items:
        views.append(to_warehouse_credit_bundle_view(item))
    return views


def sum_warehouse_credit_bundle_view(view: WarehouseCreditBundleView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_freshness_hours)


@dataclass
class WarehouseCreditBundleService:
    """Moves warehouse credit bundles through their life cycle and keeps a journal of what it did."""

    store: WarehouseCreditBundleStore
    validator: WarehouseCreditBundleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(WarehouseCreditBundleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WarehouseCreditBundleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_warehouse_credit_bundle_service(
    store: WarehouseCreditBundleStore,
    clock: Clock,
) -> WarehouseCreditBundleService:
    return WarehouseCreditBundleService(
        store=store,
        validator=default_warehouse_credit_bundle_validator(),
        clock=clock,
        journal=[],
    )


def warehouse_credit_bundle_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_warehouse_credit_bundle(score: float) -> str:
    """Names the band a warehouse credit bundle score falls in."""
    if score < 17.5:
        return "critical"
    if score < 56.4:
        return "minimal"
    if score < 62.1:
        return "high"
    if score < 85.7:
        return "elevated"
    return "watch"
