"""Seasonal storage tier notices: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalStorageTierNoticeStatus(StrEnum):
    """Where a seasonal storage tier notice is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalStorageTierNotice:
    """A seasonal storage tier notice. Its code is unique within a tenant."""

    code: str
    title: str
    owner_team: str
    currency: str
    archived: bool
    reviewer: str
    feature_name: str
    category: str
    owner_id: str
    amount: float
    status: SeasonalStorageTierNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalStorageTierNoticeStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalStorageTierNoticeStatus) -> bool:
        match self.status:
            case SeasonalStorageTierNoticeStatus.PROPOSED:
                return next_ == SeasonalStorageTierNoticeStatus.APPROVED or next_ == SeasonalStorageTierNoticeStatus.WITHDRAWN
            case SeasonalStorageTierNoticeStatus.APPROVED:
                return next_ == SeasonalStorageTierNoticeStatus.WITHDRAWN
            case SeasonalStorageTierNoticeStatus.REJECTED:
                match next_:
                    case SeasonalStorageTierNoticeStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalStorageTierNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal storage tier notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> SeasonalStorageTierNotice:
        return SeasonalStorageTierNotice(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            currency=self.currency,
            archived=self.archived,
            reviewer=self.reviewer,
            feature_name=self.feature_name,
            category=self.category,
            owner_id=self.owner_id,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_seasonal_storage_tier_notice(code: str, title: str) -> SeasonalStorageTierNotice:
    """Starts a seasonal storage tier notice in status proposed."""
    return SeasonalStorageTierNotice(
        code=code,
        title=title,
        owner_team="",
        currency="",
        archived=False,
        reviewer="",
        feature_name="",
        category="",
        owner_id="",
        amount=0.0,
        status=SeasonalStorageTierNoticeStatus.PROPOSED,
    )


class SeasonalStorageTierNoticeRule(Protocol):
    """A rule a seasonal storage tier notice must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalStorageTierNotice) -> list[str]: ...


@dataclass
class SeasonalStorageTierNoticeAmountRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalStorageTierNotice) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class SeasonalStorageTierNoticeTitleLengthRule:
    max_length: int

    def check(self, item: SeasonalStorageTierNotice) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalStorageTierNoticeOwnerTeamLengthRule:
    max_length: int

    def check(self, item: SeasonalStorageTierNotice) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalStorageTierNoticeCurrencyLengthRule:
    max_length: int

    def check(self, item: SeasonalStorageTierNotice) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalStorageTierNoticeArchivedGuardRule:
    limit: float

    def check(self, item: SeasonalStorageTierNotice) -> list[str]:
        if item.archived and item.amount > self.limit:
            return [f"amount {item.amount} exceeds {self.limit} while archived"]
        return []


@dataclass
class SeasonalStorageTierNoticeAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: SeasonalStorageTierNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is out of range"]
        return []


@dataclass
class SeasonalStorageTierNoticeValidator:
    """Runs every rule of a seasonal storage tier notice."""

    rules: list[SeasonalStorageTierNoticeRule]

    def validate(self, item: SeasonalStorageTierNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalStorageTierNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalStorageTierNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_storage_tier_notice_validator() -> SeasonalStorageTierNoticeValidator:
    return SeasonalStorageTierNoticeValidator(
        rules=[SeasonalStorageTierNoticeAmountRangeRule(min=4.6, max=4398.1), SeasonalStorageTierNoticeTitleLengthRule(max_length=64), SeasonalStorageTierNoticeOwnerTeamLengthRule(max_length=1000), SeasonalStorageTierNoticeCurrencyLengthRule(max_length=64), SeasonalStorageTierNoticeArchivedGuardRule(limit=6.6), SeasonalStorageTierNoticeAllowedOwnerTeamRule(allowed=["manual", "pending", "seasonal"])],
    )


class SeasonalStorageTierNoticeStore(Protocol):
    """Keeps seasonal storage tier notices by code."""

    def find(self, code: str) -> SeasonalStorageTierNotice | None: ...

    def save(self, item: SeasonalStorageTierNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalStorageTierNotice]: ...


@dataclass
class MemorySeasonalStorageTierNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalStorageTierNotice]
    order: list[str]

    def find(self, code: str) -> SeasonalStorageTierNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalStorageTierNotice) -> None:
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

    def list(self) -> list[SeasonalStorageTierNotice]:
        out: list[SeasonalStorageTierNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_storage_tier_notice_store() -> SeasonalStorageTierNoticeStore:
    return MemorySeasonalStorageTierNoticeStore(items={}, order=[])


@dataclass
class CachedSeasonalStorageTierNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalStorageTierNoticeStore
    entries: dict[str, SeasonalStorageTierNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalStorageTierNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalStorageTierNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalStorageTierNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalStorageTierNotice]:
        return self.inner.list()


def new_cached_seasonal_storage_tier_notice_store(
    inner: MemorySeasonalStorageTierNoticeStore,
    ttl: int,
    clock: Clock,
) -> SeasonalStorageTierNoticeStore:
    return CachedSeasonalStorageTierNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalStorageTierNoticeQuery:
    """Selects seasonal storage tier notices. Empty fields match all."""

    owner_team: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalStorageTierNotice) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalStorageTierNotice]) -> list[SeasonalStorageTierNotice]:
        matched: list[SeasonalStorageTierNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_storage_tier_notices(
    store: SeasonalStorageTierNoticeStore,
    query: SeasonalStorageTierNoticeQuery,
) -> list[SeasonalStorageTierNotice]:
    return query.apply(store.list())


@dataclass
class SeasonalStorageTierNoticeReport:
    """Totals of seasonal storage tier notices by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_seasonal_storage_tier_notice_report(
    title: str,
    items: list[SeasonalStorageTierNotice],
    clock: Clock,
) -> SeasonalStorageTierNoticeReport:
    groups: dict[str, list[SeasonalStorageTierNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalStorageTierNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return SeasonalStorageTierNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalStorageTierNoticeService:
    """Moves seasonal storage tier notices through their life cycle and keeps a journal of what it did."""

    store: SeasonalStorageTierNoticeStore
    validator: SeasonalStorageTierNoticeValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal storage tier notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalStorageTierNoticeStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal storage tier notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalStorageTierNoticeStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_seasonal_storage_tier_notice_service(
    store: SeasonalStorageTierNoticeStore,
    clock: Clock,
) -> SeasonalStorageTierNoticeService:
    return SeasonalStorageTierNoticeService(
        store=store,
        validator=default_seasonal_storage_tier_notice_validator(),
        clock=clock,
        journal=[],
    )


def seasonal_storage_tier_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def seasonal_storage_tier_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62076.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62076.0:
            break
        spent += amount
        accepted += 1
    return accepted
