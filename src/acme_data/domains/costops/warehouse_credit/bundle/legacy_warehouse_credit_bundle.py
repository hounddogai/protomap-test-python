"""Legacy warehouse credit bundles: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyWarehouseCreditBundleStatus(StrEnum):
    """Where a legacy warehouse credit bundle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyWarehouseCreditBundle:
    """A legacy warehouse credit bundle as the warehouse credit team keeps it."""

    code: str
    title: str
    region: str
    pinned: bool
    model_id: str
    channel: str
    score: float
    status: LegacyWarehouseCreditBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyWarehouseCreditBundleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyWarehouseCreditBundleStatus) -> bool:
        match self.status:
            case LegacyWarehouseCreditBundleStatus.NEW:
                return next_ == LegacyWarehouseCreditBundleStatus.RUNNING or next_ == LegacyWarehouseCreditBundleStatus.DONE
            case LegacyWarehouseCreditBundleStatus.QUEUED:
                match next_:
                    case LegacyWarehouseCreditBundleStatus.RUNNING | LegacyWarehouseCreditBundleStatus.DONE:
                        return True
                return False
            case LegacyWarehouseCreditBundleStatus.RUNNING:
                return next_ == LegacyWarehouseCreditBundleStatus.DONE or next_ == LegacyWarehouseCreditBundleStatus.FAILED
            case LegacyWarehouseCreditBundleStatus.DONE:
                return next_ == LegacyWarehouseCreditBundleStatus.FAILED
        return False

    def move_to(self, next_: LegacyWarehouseCreditBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy warehouse credit bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy warehouse credit bundle'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> LegacyWarehouseCreditBundle:
        return LegacyWarehouseCreditBundle(
            code=self.code,
            title=self.title,
            region=self.region,
            pinned=self.pinned,
            model_id=self.model_id,
            channel=self.channel,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_legacy_warehouse_credit_bundle(code: str, title: str) -> LegacyWarehouseCreditBundle:
    """Starts a legacy warehouse credit bundle in status new."""
    return LegacyWarehouseCreditBundle(
        code=code,
        title=title,
        region="",
        pinned=False,
        model_id="",
        channel="",
        score=0.0,
        status=LegacyWarehouseCreditBundleStatus.NEW,
    )


class LegacyWarehouseCreditBundleRule(Protocol):
    """A rule a legacy warehouse credit bundle must pass. Check returns its problems, or none."""

    def check(self, item: LegacyWarehouseCreditBundle) -> list[str]: ...


@dataclass
class LegacyWarehouseCreditBundleRequiredCodeRule:
    message: str

    def check(self, item: LegacyWarehouseCreditBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyWarehouseCreditBundleRequiredTitleRule:
    message: str

    def check(self, item: LegacyWarehouseCreditBundle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyWarehouseCreditBundleRegionLengthRule:
    max_length: int

    def check(self, item: LegacyWarehouseCreditBundle) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyWarehouseCreditBundlePinnedGuardRule:
    limit: float

    def check(self, item: LegacyWarehouseCreditBundle) -> list[str]:
        if item.pinned and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while pinned"]
        return []


@dataclass
class LegacyWarehouseCreditBundleValidator:
    """Runs every rule of a legacy warehouse credit bundle."""

    rules: list[LegacyWarehouseCreditBundleRule]

    def validate(self, item: LegacyWarehouseCreditBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyWarehouseCreditBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyWarehouseCreditBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_warehouse_credit_bundle_validator() -> LegacyWarehouseCreditBundleValidator:
    return LegacyWarehouseCreditBundleValidator(
        rules=[LegacyWarehouseCreditBundleRequiredCodeRule(message="legacy warehouse credit bundle needs this field"), LegacyWarehouseCreditBundleRequiredTitleRule(message="legacy warehouse credit bundle needs an entry"), LegacyWarehouseCreditBundleRegionLengthRule(max_length=255), LegacyWarehouseCreditBundlePinnedGuardRule(limit=3.8)],
    )


class LegacyWarehouseCreditBundleStore(Protocol):
    """Keeps legacy warehouse credit bundles by code."""

    def find(self, code: str) -> LegacyWarehouseCreditBundle | None: ...

    def save(self, item: LegacyWarehouseCreditBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyWarehouseCreditBundle]: ...


@dataclass
class MemoryLegacyWarehouseCreditBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyWarehouseCreditBundle]
    order: list[str]

    def find(self, code: str) -> LegacyWarehouseCreditBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyWarehouseCreditBundle) -> None:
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

    def list(self) -> list[LegacyWarehouseCreditBundle]:
        out: list[LegacyWarehouseCreditBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_warehouse_credit_bundle_store() -> LegacyWarehouseCreditBundleStore:
    return MemoryLegacyWarehouseCreditBundleStore(items={}, order=[])


@dataclass
class CachedLegacyWarehouseCreditBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyWarehouseCreditBundleStore
    entries: dict[str, LegacyWarehouseCreditBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyWarehouseCreditBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyWarehouseCreditBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyWarehouseCreditBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyWarehouseCreditBundle]:
        return self.inner.list()


def new_cached_legacy_warehouse_credit_bundle_store(
    inner: MemoryLegacyWarehouseCreditBundleStore,
    ttl: int,
    clock: Clock,
) -> LegacyWarehouseCreditBundleStore:
    return CachedLegacyWarehouseCreditBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyWarehouseCreditBundleQuery:
    """Selects legacy warehouse credit bundles. Empty fields match all."""

    region: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyWarehouseCreditBundle) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyWarehouseCreditBundle]) -> list[LegacyWarehouseCreditBundle]:
        matched: list[LegacyWarehouseCreditBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_warehouse_credit_bundles(
    store: LegacyWarehouseCreditBundleStore,
    query: LegacyWarehouseCreditBundleQuery,
) -> list[LegacyWarehouseCreditBundle]:
    return query.apply(store.list())


@dataclass
class LegacyWarehouseCreditBundleReport:
    """Totals of legacy warehouse credit bundles by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_legacy_warehouse_credit_bundle_report(
    title: str,
    items: list[LegacyWarehouseCreditBundle],
    clock: Clock,
) -> LegacyWarehouseCreditBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return LegacyWarehouseCreditBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyWarehouseCreditBundleDesk:
    """Moves legacy warehouse credit bundles through their life cycle and keeps a journal of what it did."""

    store: LegacyWarehouseCreditBundleStore
    validator: LegacyWarehouseCreditBundleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy warehouse credit bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyWarehouseCreditBundleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy warehouse credit bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyWarehouseCreditBundleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_legacy_warehouse_credit_bundle_desk(
    store: LegacyWarehouseCreditBundleStore,
    clock: Clock,
) -> LegacyWarehouseCreditBundleDesk:
    return LegacyWarehouseCreditBundleDesk(
        store=store,
        validator=default_legacy_warehouse_credit_bundle_validator(),
        clock=clock,
        journal=[],
    )


def legacy_warehouse_credit_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def classify_legacy_warehouse_credit_bundle(score: float) -> str:
    """Names the band a legacy warehouse credit bundle score falls in."""
    if score < 8.6:
        return "critical"
    if score < 15.4:
        return "minimal"
    if score < 83.9:
        return "ok"
    return "high"
