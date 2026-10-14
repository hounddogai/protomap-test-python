"""Legacy deployment entries: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyDeploymentEntryStatus(StrEnum):
    """Where a legacy deployment entry is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyDeploymentEntry:
    """A legacy deployment entry as the deployment team keeps it."""

    code: str
    name: str
    tags: list[str]
    unit: str
    batch_size: int
    source: str
    weight: float
    amount: float
    contact_email: str
    status: LegacyDeploymentEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyDeploymentEntryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyDeploymentEntryStatus) -> bool:
        match self.status:
            case LegacyDeploymentEntryStatus.IDLE:
                return next_ == LegacyDeploymentEntryStatus.WARMING
            case LegacyDeploymentEntryStatus.WARMING:
                match next_:
                    case LegacyDeploymentEntryStatus.DRAINING | LegacyDeploymentEntryStatus.STOPPED:
                        return True
                return False
            case LegacyDeploymentEntryStatus.READY:
                match next_:
                    case LegacyDeploymentEntryStatus.DRAINING:
                        return True
                return False
            case LegacyDeploymentEntryStatus.DRAINING:
                match next_:
                    case LegacyDeploymentEntryStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyDeploymentEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy deployment entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_volume(self) -> float:
        return round(float(self.batch_size) - self.weight, 2)

    def copy(self) -> LegacyDeploymentEntry:
        return LegacyDeploymentEntry(
            code=self.code,
            name=self.name,
            tags=self.tags,
            unit=self.unit,
            batch_size=self.batch_size,
            source=self.source,
            weight=self.weight,
            amount=self.amount,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_legacy_deployment_entry(code: str, name: str) -> LegacyDeploymentEntry:
    """Starts a legacy deployment entry in status idle."""
    return LegacyDeploymentEntry(
        code=code,
        name=name,
        tags=[],
        unit="",
        batch_size=0,
        source="",
        weight=0.0,
        amount=0.0,
        contact_email="",
        status=LegacyDeploymentEntryStatus.IDLE,
    )


class LegacyDeploymentEntryRule(Protocol):
    """A rule a legacy deployment entry must pass. Check returns its problems, or none."""

    def check(self, item: LegacyDeploymentEntry) -> list[str]: ...


@dataclass
class LegacyDeploymentEntryRequiredNameRule:
    message: str

    def check(self, item: LegacyDeploymentEntry) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyDeploymentEntryBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: LegacyDeploymentEntry) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyDeploymentEntryNameLengthRule:
    max_length: int

    def check(self, item: LegacyDeploymentEntry) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyDeploymentEntryCodePrefixRule:
    prefix: str

    def check(self, item: LegacyDeploymentEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyDeploymentEntryRequiredUnitRule:
    message: str

    def check(self, item: LegacyDeploymentEntry) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyDeploymentEntryTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: LegacyDeploymentEntry) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class LegacyDeploymentEntryValidator:
    """Runs every rule of a legacy deployment entry."""

    rules: list[LegacyDeploymentEntryRule]

    def validate(self, item: LegacyDeploymentEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyDeploymentEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyDeploymentEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_deployment_entry_validator() -> LegacyDeploymentEntryValidator:
    return LegacyDeploymentEntryValidator(
        rules=[LegacyDeploymentEntryRequiredNameRule(message="legacy deployment entry needs this field"), LegacyDeploymentEntryBatchSizeRangeRule(min=1000, max=1000), LegacyDeploymentEntryNameLengthRule(max_length=1000), LegacyDeploymentEntryCodePrefixRule(prefix="X"), LegacyDeploymentEntryRequiredUnitRule(message="legacy deployment entry needs a value"), LegacyDeploymentEntryTagsLimitRule(max_count=1000, banned=["primary", "rolling", "lenient"])],
    )


class LegacyDeploymentEntryStore(Protocol):
    """Keeps legacy deployment entries by code."""

    def find(self, code: str) -> LegacyDeploymentEntry | None: ...

    def save(self, item: LegacyDeploymentEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyDeploymentEntry]: ...


@dataclass
class MemoryLegacyDeploymentEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyDeploymentEntry]
    order: list[str]

    def find(self, code: str) -> LegacyDeploymentEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyDeploymentEntry) -> None:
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

    def list(self) -> list[LegacyDeploymentEntry]:
        out: list[LegacyDeploymentEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_deployment_entry_store() -> LegacyDeploymentEntryStore:
    return MemoryLegacyDeploymentEntryStore(items={}, order=[])


@dataclass
class CachedLegacyDeploymentEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyDeploymentEntryStore
    entries: dict[str, LegacyDeploymentEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyDeploymentEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyDeploymentEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyDeploymentEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyDeploymentEntry]:
        return self.inner.list()


def new_cached_legacy_deployment_entry_store(
    inner: MemoryLegacyDeploymentEntryStore,
    ttl: int,
    clock: Clock,
) -> LegacyDeploymentEntryStore:
    return CachedLegacyDeploymentEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyDeploymentEntryQuery:
    """Selects legacy deployment entries. Empty fields match all."""

    unit: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyDeploymentEntry) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyDeploymentEntry]) -> list[LegacyDeploymentEntry]:
        matched: list[LegacyDeploymentEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_deployment_entries(
    store: LegacyDeploymentEntryStore,
    query: LegacyDeploymentEntryQuery,
) -> list[LegacyDeploymentEntry]:
    return query.apply(store.list())


@dataclass
class LegacyDeploymentEntryView:
    """How screens and exports show a legacy deployment entry."""

    code: str
    name: str
    unit_text: str
    batch_size: str
    source: str
    weight: str
    amount: str
    contact_email: str
    status_label: str


def to_legacy_deployment_entry_view(item: LegacyDeploymentEntry) -> LegacyDeploymentEntryView:
    return LegacyDeploymentEntryView(
        code=truncate(item.code, 80),
        name=truncate(item.name, 64),
        unit_text=truncate(item.unit, 120),
        batch_size=str(item.batch_size),
        source=truncate(item.source, 64),
        weight=format(item.weight, ".2f"),
        amount=format(item.amount, ".2f"),
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_deployment_entry_views(items: list[LegacyDeploymentEntry]) -> list[LegacyDeploymentEntryView]:
    views: list[LegacyDeploymentEntryView] = []
    for item in items:
        views.append(to_legacy_deployment_entry_view(item))
    return views


def sum_legacy_deployment_entry_view(view: LegacyDeploymentEntryView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_weight = float(view.weight)
    parsed_amount = float(view.amount)
    return float(parsed_batch_size) + parsed_weight + parsed_amount


@dataclass
class LegacyDeploymentEntryReport:
    """Totals of legacy deployment entries by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_legacy_deployment_entry_report(
    title: str,
    items: list[LegacyDeploymentEntry],
    clock: Clock,
) -> LegacyDeploymentEntryReport:
    groups: dict[str, list[LegacyDeploymentEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyDeploymentEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return LegacyDeploymentEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_deployment_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 44047.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 44047.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_deployment_entry_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def legacy_deployment_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_legacy_deployment_entry(score: float) -> str:
    """Names the band a legacy deployment entry score falls in."""
    if score < 21.2:
        return "minimal"
    if score < 27.8:
        return "elevated"
    if score < 57.7:
        return "ok"
    return "critical"
