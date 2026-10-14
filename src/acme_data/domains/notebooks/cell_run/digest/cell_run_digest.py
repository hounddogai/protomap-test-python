"""Cell run digests: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CellRunDigestStatus(StrEnum):
    """Where a cell run digest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CellRunDigest:
    """The record of a cell run digest and its current status."""

    code: str
    label: str
    channel: str
    limit: int
    grace_days: int
    discount: float
    quantity: int
    schema_version: int
    status: CellRunDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunDigestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CellRunDigestStatus) -> bool:
        match self.status:
            case CellRunDigestStatus.REQUESTED:
                return next_ == CellRunDigestStatus.GRANTED or next_ == CellRunDigestStatus.REVOKED
            case CellRunDigestStatus.GRANTED:
                return next_ == CellRunDigestStatus.REVOKED or next_ == CellRunDigestStatus.EXPIRED
            case CellRunDigestStatus.REVOKED:
                match next_:
                    case CellRunDigestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CellRunDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_exposure(self) -> float:
        return round(float(self.quantity) + float(self.limit), 2)

    def copy(self) -> CellRunDigest:
        return CellRunDigest(
            code=self.code,
            label=self.label,
            channel=self.channel,
            limit=self.limit,
            grace_days=self.grace_days,
            discount=self.discount,
            quantity=self.quantity,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_cell_run_digest(code: str, label: str) -> CellRunDigest:
    """Starts a cell run digest in status requested."""
    return CellRunDigest(
        code=code,
        label=label,
        channel="",
        limit=0,
        grace_days=0,
        discount=0.0,
        quantity=0,
        schema_version=0,
        status=CellRunDigestStatus.REQUESTED,
    )


class CellRunDigestRule(Protocol):
    """A rule a cell run digest must pass. Check returns its problems, or none."""

    def check(self, item: CellRunDigest) -> list[str]: ...


@dataclass
class CellRunDigestAllowedLabelRule:
    allowed: list[str]

    def check(self, item: CellRunDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is out of range"]
        return []


@dataclass
class CellRunDigestLimitRangeRule:
    min: int
    max: int

    def check(self, item: CellRunDigest) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunDigestRequiredChannelRule:
    message: str

    def check(self, item: CellRunDigest) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunDigestCodePrefixRule:
    prefix: str

    def check(self, item: CellRunDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CellRunDigestGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: CellRunDigest) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class CellRunDigestValidator:
    """Runs every rule of a cell run digest."""

    rules: list[CellRunDigestRule]

    def validate(self, item: CellRunDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CellRunDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_digest_validator() -> CellRunDigestValidator:
    return CellRunDigestValidator(
        rules=[CellRunDigestAllowedLabelRule(allowed=[]), CellRunDigestLimitRangeRule(min=16, max=255), CellRunDigestRequiredChannelRule(message="cell run digest needs an entry"), CellRunDigestCodePrefixRule(prefix="ACM"), CellRunDigestGraceDaysRangeRule(min=120, max=3600)],
    )


class CellRunDigestStore(Protocol):
    """Keeps cell run digests by code."""

    def find(self, code: str) -> CellRunDigest | None: ...

    def save(self, item: CellRunDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunDigest]: ...


@dataclass
class MemoryCellRunDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunDigest]
    order: list[str]

    def find(self, code: str) -> CellRunDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunDigest) -> None:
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

    def list(self) -> list[CellRunDigest]:
        out: list[CellRunDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_digest_store() -> CellRunDigestStore:
    return MemoryCellRunDigestStore(items={}, order=[])


@dataclass
class CachedCellRunDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunDigestStore
    entries: dict[str, CellRunDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunDigest]:
        return self.inner.list()


def new_cached_cell_run_digest_store(inner: MemoryCellRunDigestStore, ttl: int, clock: Clock) -> CellRunDigestStore:
    return CachedCellRunDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunDigestQuery:
    """Selects cell run digests. Empty fields match all."""

    channel: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunDigest) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunDigest]) -> list[CellRunDigest]:
        matched: list[CellRunDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_digests(store: CellRunDigestStore, query: CellRunDigestQuery) -> list[CellRunDigest]:
    return query.apply(store.list())


@dataclass
class CellRunDigestView:
    """How screens and exports show a cell run digest."""

    code: str
    label_text: str
    channel: str
    limit_text: str
    grace_days_text: str
    discount_text: str
    quantity_text: str
    schema_version: str
    status_label: str


def to_cell_run_digest_view(item: CellRunDigest) -> CellRunDigestView:
    return CellRunDigestView(
        code=truncate(item.code, 40),
        label_text=item.label,
        channel=item.channel,
        limit_text=str(item.limit),
        grace_days_text=str(item.grace_days),
        discount_text=format(item.discount, ".2f"),
        quantity_text=str(item.quantity),
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_digest_views(items: list[CellRunDigest]) -> list[CellRunDigestView]:
    views: list[CellRunDigestView] = []
    for item in items:
        views.append(to_cell_run_digest_view(item))
    return views


def sum_cell_run_digest_view(view: CellRunDigestView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_grace_days = int(view.grace_days_text)
    parsed_discount = float(view.discount_text)
    return float(parsed_limit) + float(parsed_grace_days) + parsed_discount


@dataclass
class CellRunDigestReport:
    """Totals of cell run digests by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_cell_run_digest_report(title: str, items: list[CellRunDigest], clock: Clock) -> CellRunDigestReport:
    groups: dict[str, list[CellRunDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CellRunDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return CellRunDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cell_run_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96811.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96811.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_cell_run_digest(score: float) -> str:
    """Names the band a cell run digest score falls in."""
    if score < 20.5:
        return "low"
    if score < 51.5:
        return "watch"
    if score < 67.4:
        return "minimal"
    if score < 72.4:
        return "medium"
    return "critical"


def merge_cell_run_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_cell_run_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cell-run-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
