"""Lenient sync run agreements: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientSyncRunAgreementStatus(StrEnum):
    """Where a lenient sync run agreement is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientSyncRunAgreement:
    """One lenient sync run agreement, with what the planners need to act on it."""

    code: str
    title: str
    bytes_scanned: int
    retries: int
    owner_id: str
    ratio: float
    channel: str
    minimum: float
    currency: str
    status: LenientSyncRunAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientSyncRunAgreementStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientSyncRunAgreementStatus) -> bool:
        match self.status:
            case LenientSyncRunAgreementStatus.IDLE:
                return next_ == LenientSyncRunAgreementStatus.DRAINING or next_ == LenientSyncRunAgreementStatus.STOPPED
            case LenientSyncRunAgreementStatus.WARMING:
                match next_:
                    case LenientSyncRunAgreementStatus.READY | LenientSyncRunAgreementStatus.STOPPED:
                        return True
                return False
            case LenientSyncRunAgreementStatus.READY:
                return next_ == LenientSyncRunAgreementStatus.DRAINING or next_ == LenientSyncRunAgreementStatus.STOPPED
            case LenientSyncRunAgreementStatus.DRAINING:
                return next_ == LenientSyncRunAgreementStatus.STOPPED
        return False

    def move_to(self, next_: LenientSyncRunAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient sync run agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient sync run agreement'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.retries) + float(self.bytes_scanned), 2)

    def copy(self) -> LenientSyncRunAgreement:
        return LenientSyncRunAgreement(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            retries=self.retries,
            owner_id=self.owner_id,
            ratio=self.ratio,
            channel=self.channel,
            minimum=self.minimum,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_lenient_sync_run_agreement(code: str, title: str) -> LenientSyncRunAgreement:
    """Starts a lenient sync run agreement in status idle."""
    return LenientSyncRunAgreement(
        code=code,
        title=title,
        bytes_scanned=0,
        retries=0,
        owner_id="",
        ratio=0.0,
        channel="",
        minimum=0.0,
        currency="",
        status=LenientSyncRunAgreementStatus.IDLE,
    )


class LenientSyncRunAgreementRule(Protocol):
    """A rule a lenient sync run agreement must pass. Check returns its problems, or none."""

    def check(self, item: LenientSyncRunAgreement) -> list[str]: ...


@dataclass
class LenientSyncRunAgreementRequiredOwnerIdRule:
    message: str

    def check(self, item: LenientSyncRunAgreement) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientSyncRunAgreementMinimumRangeRule:
    min: float
    max: float

    def check(self, item: LenientSyncRunAgreement) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientSyncRunAgreementRatioRangeRule:
    min: float
    max: float

    def check(self, item: LenientSyncRunAgreement) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class LenientSyncRunAgreementRetriesRangeRule:
    min: int
    max: int

    def check(self, item: LenientSyncRunAgreement) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class LenientSyncRunAgreementTitleLengthRule:
    max_length: int

    def check(self, item: LenientSyncRunAgreement) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientSyncRunAgreementValidator:
    """Runs every rule of a lenient sync run agreement."""

    rules: list[LenientSyncRunAgreementRule]

    def validate(self, item: LenientSyncRunAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientSyncRunAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientSyncRunAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_sync_run_agreement_validator() -> LenientSyncRunAgreementValidator:
    return LenientSyncRunAgreementValidator(
        rules=[LenientSyncRunAgreementRequiredOwnerIdRule(message="lenient sync run agreement needs an entry"), LenientSyncRunAgreementMinimumRangeRule(min=1.5, max=4259.8), LenientSyncRunAgreementRatioRangeRule(min=9.5, max=645.4), LenientSyncRunAgreementRetriesRangeRule(min=64, max=80), LenientSyncRunAgreementTitleLengthRule(max_length=16)],
    )


class LenientSyncRunAgreementStore(Protocol):
    """Keeps lenient sync run agreements by code."""

    def find(self, code: str) -> LenientSyncRunAgreement | None: ...

    def save(self, item: LenientSyncRunAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientSyncRunAgreement]: ...


@dataclass
class MemoryLenientSyncRunAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientSyncRunAgreement]
    order: list[str]

    def find(self, code: str) -> LenientSyncRunAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientSyncRunAgreement) -> None:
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

    def list(self) -> list[LenientSyncRunAgreement]:
        out: list[LenientSyncRunAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_sync_run_agreement_store() -> LenientSyncRunAgreementStore:
    return MemoryLenientSyncRunAgreementStore(items={}, order=[])


@dataclass
class CachedLenientSyncRunAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientSyncRunAgreementStore
    entries: dict[str, LenientSyncRunAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientSyncRunAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientSyncRunAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientSyncRunAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientSyncRunAgreement]:
        return self.inner.list()


def new_cached_lenient_sync_run_agreement_store(
    inner: MemoryLenientSyncRunAgreementStore,
    ttl: int,
    clock: Clock,
) -> LenientSyncRunAgreementStore:
    return CachedLenientSyncRunAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientSyncRunAgreementQuery:
    """Selects lenient sync run agreements. Empty fields match all."""

    channel: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientSyncRunAgreement) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientSyncRunAgreement]) -> list[LenientSyncRunAgreement]:
        matched: list[LenientSyncRunAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_sync_run_agreements(
    store: LenientSyncRunAgreementStore,
    query: LenientSyncRunAgreementQuery,
) -> list[LenientSyncRunAgreement]:
    return query.apply(store.list())


@dataclass
class LenientSyncRunAgreementView:
    """How screens and exports show a lenient sync run agreement."""

    code_text: str
    title: str
    bytes_scanned: str
    retries: str
    owner_id: str
    ratio: str
    channel: str
    minimum: str
    currency: str
    status_label: str


def to_lenient_sync_run_agreement_view(item: LenientSyncRunAgreement) -> LenientSyncRunAgreementView:
    return LenientSyncRunAgreementView(
        code_text=item.code,
        title=item.title,
        bytes_scanned=str(item.bytes_scanned),
        retries=str(item.retries),
        owner_id=item.owner_id,
        ratio=format(item.ratio, ".2f"),
        channel=truncate(item.channel, 40),
        minimum=format(item.minimum, ".2f"),
        currency=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_sync_run_agreement_views(items: list[LenientSyncRunAgreement]) -> list[LenientSyncRunAgreementView]:
    views: list[LenientSyncRunAgreementView] = []
    for item in items:
        views.append(to_lenient_sync_run_agreement_view(item))
    return views


def sum_lenient_sync_run_agreement_view(view: LenientSyncRunAgreementView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_retries = int(view.retries)
    parsed_ratio = float(view.ratio)
    return float(parsed_bytes_scanned) + float(parsed_retries) + parsed_ratio


@dataclass
class LenientSyncRunAgreementReport:
    """Totals of lenient sync run agreements by channel."""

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


def build_lenient_sync_run_agreement_report(
    title: str,
    items: list[LenientSyncRunAgreement],
    clock: Clock,
) -> LenientSyncRunAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return LenientSyncRunAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_lenient_sync_run_agreement(score: float) -> str:
    """Names the band a lenient sync run agreement score falls in."""
    if score < 17.4:
        return "ok"
    if score < 93.9:
        return "minimal"
    return "critical"


def lenient_sync_run_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_sync_run_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51082.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51082.0:
            break
        spent += amount
        accepted += 1
    return accepted
