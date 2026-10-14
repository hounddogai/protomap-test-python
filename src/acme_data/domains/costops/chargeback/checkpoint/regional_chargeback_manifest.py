"""Regional chargeback manifests: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalChargebackManifestStatus(StrEnum):
    """Where a regional chargeback manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalChargebackManifest:
    """A regional chargeback manifest as the chargeback team keeps it."""

    code: str
    title: str
    attempts: int
    tags: list[str]
    locale: str
    dataset_id: str
    row_count: int
    status: RegionalChargebackManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalChargebackManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalChargebackManifestStatus) -> bool:
        match self.status:
            case RegionalChargebackManifestStatus.DRAFT:
                return next_ == RegionalChargebackManifestStatus.PENDING or next_ == RegionalChargebackManifestStatus.SUSPENDED
            case RegionalChargebackManifestStatus.PENDING:
                return next_ == RegionalChargebackManifestStatus.ACTIVE
            case RegionalChargebackManifestStatus.ACTIVE:
                return next_ == RegionalChargebackManifestStatus.CLOSED
            case RegionalChargebackManifestStatus.SUSPENDED:
                return next_ == RegionalChargebackManifestStatus.CLOSED
        return False

    def move_to(self, next_: RegionalChargebackManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional chargeback manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_exposure(self) -> float:
        return round(float(self.attempts) + float(self.row_count), 2)

    def copy(self) -> RegionalChargebackManifest:
        return RegionalChargebackManifest(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            tags=self.tags,
            locale=self.locale,
            dataset_id=self.dataset_id,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_regional_chargeback_manifest(code: str, title: str) -> RegionalChargebackManifest:
    """Starts a regional chargeback manifest in status draft."""
    return RegionalChargebackManifest(
        code=code,
        title=title,
        attempts=0,
        tags=[],
        locale="",
        dataset_id="",
        row_count=0,
        status=RegionalChargebackManifestStatus.DRAFT,
    )


class RegionalChargebackManifestRule(Protocol):
    """A rule a regional chargeback manifest must pass. Check returns its problems, or none."""

    def check(self, item: RegionalChargebackManifest) -> list[str]: ...


@dataclass
class RegionalChargebackManifestRequiredTitleRule:
    message: str

    def check(self, item: RegionalChargebackManifest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalChargebackManifestRequiredDatasetIdRule:
    message: str

    def check(self, item: RegionalChargebackManifest) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalChargebackManifestCodePrefixRule:
    prefix: str

    def check(self, item: RegionalChargebackManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalChargebackManifestLocaleLengthRule:
    max_length: int

    def check(self, item: RegionalChargebackManifest) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalChargebackManifestAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: RegionalChargebackManifest) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalChargebackManifestValidator:
    """Runs every rule of a regional chargeback manifest."""

    rules: list[RegionalChargebackManifestRule]

    def validate(self, item: RegionalChargebackManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalChargebackManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalChargebackManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_chargeback_manifest_validator() -> RegionalChargebackManifestValidator:
    return RegionalChargebackManifestValidator(
        rules=[RegionalChargebackManifestRequiredTitleRule(message="regional chargeback manifest needs an entry"), RegionalChargebackManifestRequiredDatasetIdRule(message="regional chargeback manifest needs a value"), RegionalChargebackManifestCodePrefixRule(prefix="REF"), RegionalChargebackManifestLocaleLengthRule(max_length=80), RegionalChargebackManifestAttemptsRangeRule(min=32, max=255)],
    )


class RegionalChargebackManifestStore(Protocol):
    """Keeps regional chargeback manifests by code."""

    def find(self, code: str) -> RegionalChargebackManifest | None: ...

    def save(self, item: RegionalChargebackManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalChargebackManifest]: ...


@dataclass
class MemoryRegionalChargebackManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalChargebackManifest]
    order: list[str]

    def find(self, code: str) -> RegionalChargebackManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalChargebackManifest) -> None:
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

    def list(self) -> list[RegionalChargebackManifest]:
        out: list[RegionalChargebackManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_chargeback_manifest_store() -> RegionalChargebackManifestStore:
    return MemoryRegionalChargebackManifestStore(items={}, order=[])


@dataclass
class CachedRegionalChargebackManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalChargebackManifestStore
    entries: dict[str, RegionalChargebackManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalChargebackManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalChargebackManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalChargebackManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalChargebackManifest]:
        return self.inner.list()


def new_cached_regional_chargeback_manifest_store(
    inner: MemoryRegionalChargebackManifestStore,
    ttl: int,
    clock: Clock,
) -> RegionalChargebackManifestStore:
    return CachedRegionalChargebackManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalChargebackManifestQuery:
    """Selects regional chargeback manifests. Empty fields match all."""

    locale: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalChargebackManifest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalChargebackManifest]) -> list[RegionalChargebackManifest]:
        matched: list[RegionalChargebackManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_chargeback_manifests(
    store: RegionalChargebackManifestStore,
    query: RegionalChargebackManifestQuery,
) -> list[RegionalChargebackManifest]:
    return query.apply(store.list())


@dataclass
class RegionalChargebackManifestReport:
    """Totals of regional chargeback manifests by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_regional_chargeback_manifest_report(
    title: str,
    items: list[RegionalChargebackManifest],
    clock: Clock,
) -> RegionalChargebackManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return RegionalChargebackManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalChargebackManifestService:
    """Moves regional chargeback manifests through their life cycle and keeps a journal of what it did."""

    store: RegionalChargebackManifestStore
    validator: RegionalChargebackManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional chargeback manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalChargebackManifestStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional chargeback manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalChargebackManifestStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_regional_chargeback_manifest_service(
    store: RegionalChargebackManifestStore,
    clock: Clock,
) -> RegionalChargebackManifestService:
    return RegionalChargebackManifestService(
        store=store,
        validator=default_regional_chargeback_manifest_validator(),
        clock=clock,
        journal=[],
    )


def regional_chargeback_manifest_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_regional_chargeback_manifest_code(code: str) -> str:
    """Puts a regional chargeback manifest code in its canonical RCM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCM-"):
        return clean
    return f"RCM-{clean.replace(' ', '-')}"


def regional_chargeback_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def merge_regional_chargeback_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
