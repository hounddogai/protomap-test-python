"""Regional view mappings: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalViewMappingStatus(StrEnum):
    """Where a regional view mapping is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalViewMapping:
    """A regional view mapping. Its code is unique within a tenant."""

    code: str
    label: str
    ratio: float
    owner_id: str
    duration_minutes: int
    freshness_hours: int
    discount: float
    locale: str
    watermark: int
    model_id: str
    status: RegionalViewMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalViewMappingStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalViewMappingStatus) -> bool:
        match self.status:
            case RegionalViewMappingStatus.NEW:
                return next_ == RegionalViewMappingStatus.RUNNING or next_ == RegionalViewMappingStatus.DONE
            case RegionalViewMappingStatus.QUEUED:
                match next_:
                    case RegionalViewMappingStatus.RUNNING:
                        return True
                return False
            case RegionalViewMappingStatus.RUNNING:
                return next_ == RegionalViewMappingStatus.DONE
            case RegionalViewMappingStatus.DONE:
                return next_ == RegionalViewMappingStatus.FAILED
        return False

    def move_to(self, next_: RegionalViewMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional view mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional view mapping'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.discount + float(self.duration_minutes), 2)

    def copy(self) -> RegionalViewMapping:
        return RegionalViewMapping(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            owner_id=self.owner_id,
            duration_minutes=self.duration_minutes,
            freshness_hours=self.freshness_hours,
            discount=self.discount,
            locale=self.locale,
            watermark=self.watermark,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_regional_view_mapping(code: str, label: str) -> RegionalViewMapping:
    """Starts a regional view mapping in status new."""
    return RegionalViewMapping(
        code=code,
        label=label,
        ratio=0.0,
        owner_id="",
        duration_minutes=0,
        freshness_hours=0,
        discount=0.0,
        locale="",
        watermark=0,
        model_id="",
        status=RegionalViewMappingStatus.NEW,
    )


class RegionalViewMappingRule(Protocol):
    """A rule a regional view mapping must pass. Check returns its problems, or none."""

    def check(self, item: RegionalViewMapping) -> list[str]: ...


@dataclass
class RegionalViewMappingRequiredLocaleRule:
    message: str

    def check(self, item: RegionalViewMapping) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalViewMappingLocaleLengthRule:
    max_length: int

    def check(self, item: RegionalViewMapping) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalViewMappingDiscountRangeRule:
    min: float
    max: float

    def check(self, item: RegionalViewMapping) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class RegionalViewMappingRequiredCodeRule:
    message: str

    def check(self, item: RegionalViewMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalViewMappingLabelLengthRule:
    max_length: int

    def check(self, item: RegionalViewMapping) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalViewMappingValidator:
    """Runs every rule of a regional view mapping."""

    rules: list[RegionalViewMappingRule]

    def validate(self, item: RegionalViewMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalViewMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalViewMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_view_mapping_validator() -> RegionalViewMappingValidator:
    return RegionalViewMappingValidator(
        rules=[RegionalViewMappingRequiredLocaleRule(message="regional view mapping needs an entry"), RegionalViewMappingLocaleLengthRule(max_length=16), RegionalViewMappingDiscountRangeRule(min=5.2, max=344.9), RegionalViewMappingRequiredCodeRule(message="regional view mapping needs this field"), RegionalViewMappingLabelLengthRule(max_length=3600)],
    )


class RegionalViewMappingStore(Protocol):
    """Keeps regional view mappings by code."""

    def find(self, code: str) -> RegionalViewMapping | None: ...

    def save(self, item: RegionalViewMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalViewMapping]: ...


@dataclass
class MemoryRegionalViewMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalViewMapping]
    order: list[str]

    def find(self, code: str) -> RegionalViewMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalViewMapping) -> None:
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

    def list(self) -> list[RegionalViewMapping]:
        out: list[RegionalViewMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_view_mapping_store() -> RegionalViewMappingStore:
    return MemoryRegionalViewMappingStore(items={}, order=[])


@dataclass
class CachedRegionalViewMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalViewMappingStore
    entries: dict[str, RegionalViewMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalViewMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalViewMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalViewMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalViewMapping]:
        return self.inner.list()


def new_cached_regional_view_mapping_store(
    inner: MemoryRegionalViewMappingStore,
    ttl: int,
    clock: Clock,
) -> RegionalViewMappingStore:
    return CachedRegionalViewMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalViewMappingQuery:
    """Selects regional view mappings. Empty fields match all."""

    locale: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalViewMapping) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalViewMapping]) -> list[RegionalViewMapping]:
        matched: list[RegionalViewMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_view_mappings(
    store: RegionalViewMappingStore,
    query: RegionalViewMappingQuery,
) -> list[RegionalViewMapping]:
    return query.apply(store.list())


@dataclass
class RegionalViewMappingReport:
    """Totals of regional view mappings by locale."""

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


def build_regional_view_mapping_report(
    title: str,
    items: list[RegionalViewMapping],
    clock: Clock,
) -> RegionalViewMappingReport:
    groups: dict[str, list[RegionalViewMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalViewMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return RegionalViewMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalViewMappingService:
    """Moves regional view mappings through their life cycle and keeps a journal of what it did."""

    store: RegionalViewMappingStore
    validator: RegionalViewMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional view mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalViewMappingStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional view mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalViewMappingStatus.FAILED)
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


def new_regional_view_mapping_service(store: RegionalViewMappingStore, clock: Clock) -> RegionalViewMappingService:
    return RegionalViewMappingService(
        store=store,
        validator=default_regional_view_mapping_validator(),
        clock=clock,
        journal=[],
    )


def normalize_regional_view_mapping_code(code: str) -> str:
    """Puts a regional view mapping code in its canonical RVM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RVM-"):
        return clean
    return f"RVM-{clean.replace(' ', '-')}"


def merge_regional_view_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_view_mapping_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
