"""Primary storage tier scores: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryStorageTierScoreStatus(StrEnum):
    """Where a primary storage tier score is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryStorageTierScore:
    """One primary storage tier score, with what the planners need to act on it."""

    code: str
    name: str
    owner_id: str
    contact_email: str
    row_count: int
    limit: int
    locale: str
    region: str
    score: float
    status: PrimaryStorageTierScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryStorageTierScoreStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryStorageTierScoreStatus) -> bool:
        match self.status:
            case PrimaryStorageTierScoreStatus.PLANNED:
                match next_:
                    case PrimaryStorageTierScoreStatus.SCHEDULED | PrimaryStorageTierScoreStatus.CANCELLED:
                        return True
                return False
            case PrimaryStorageTierScoreStatus.SCHEDULED:
                match next_:
                    case PrimaryStorageTierScoreStatus.COMPLETED:
                        return True
                return False
            case PrimaryStorageTierScoreStatus.IN_PROGRESS:
                return next_ == PrimaryStorageTierScoreStatus.COMPLETED or next_ == PrimaryStorageTierScoreStatus.CANCELLED
            case PrimaryStorageTierScoreStatus.COMPLETED:
                return next_ == PrimaryStorageTierScoreStatus.CANCELLED
        return False

    def move_to(self, next_: PrimaryStorageTierScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary storage tier score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_load(self) -> float:
        return round(self.score - float(self.row_count), 2)

    def copy(self) -> PrimaryStorageTierScore:
        return PrimaryStorageTierScore(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            contact_email=self.contact_email,
            row_count=self.row_count,
            limit=self.limit,
            locale=self.locale,
            region=self.region,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_primary_storage_tier_score(code: str, name: str) -> PrimaryStorageTierScore:
    """Starts a primary storage tier score in status planned."""
    return PrimaryStorageTierScore(
        code=code,
        name=name,
        owner_id="",
        contact_email="",
        row_count=0,
        limit=0,
        locale="",
        region="",
        score=0.0,
        status=PrimaryStorageTierScoreStatus.PLANNED,
    )


class PrimaryStorageTierScoreRule(Protocol):
    """A rule a primary storage tier score must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryStorageTierScore) -> list[str]: ...


@dataclass
class PrimaryStorageTierScoreRequiredContactEmailRule:
    message: str

    def check(self, item: PrimaryStorageTierScore) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryStorageTierScoreLimitRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryStorageTierScore) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryStorageTierScoreRequiredNameRule:
    message: str

    def check(self, item: PrimaryStorageTierScore) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryStorageTierScoreOwnerIdLengthRule:
    max_length: int

    def check(self, item: PrimaryStorageTierScore) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryStorageTierScoreCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryStorageTierScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryStorageTierScoreCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryStorageTierScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryStorageTierScoreValidator:
    """Runs every rule of a primary storage tier score."""

    rules: list[PrimaryStorageTierScoreRule]

    def validate(self, item: PrimaryStorageTierScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryStorageTierScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryStorageTierScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_storage_tier_score_validator() -> PrimaryStorageTierScoreValidator:
    return PrimaryStorageTierScoreValidator(
        rules=[PrimaryStorageTierScoreRequiredContactEmailRule(message="primary storage tier score needs an entry"), PrimaryStorageTierScoreLimitRangeRule(min=80, max=120), PrimaryStorageTierScoreRequiredNameRule(message="primary storage tier score needs this field"), PrimaryStorageTierScoreOwnerIdLengthRule(max_length=80), PrimaryStorageTierScoreCodePrefixRule(prefix="X"), PrimaryStorageTierScoreCodeLengthRule(max_length=80)],
    )


class PrimaryStorageTierScoreStore(Protocol):
    """Keeps primary storage tier scores by code."""

    def find(self, code: str) -> PrimaryStorageTierScore | None: ...

    def save(self, item: PrimaryStorageTierScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryStorageTierScore]: ...


@dataclass
class MemoryPrimaryStorageTierScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryStorageTierScore]
    order: list[str]

    def find(self, code: str) -> PrimaryStorageTierScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryStorageTierScore) -> None:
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

    def list(self) -> list[PrimaryStorageTierScore]:
        out: list[PrimaryStorageTierScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_storage_tier_score_store() -> PrimaryStorageTierScoreStore:
    return MemoryPrimaryStorageTierScoreStore(items={}, order=[])


@dataclass
class CachedPrimaryStorageTierScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryStorageTierScoreStore
    entries: dict[str, PrimaryStorageTierScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryStorageTierScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryStorageTierScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryStorageTierScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryStorageTierScore]:
        return self.inner.list()


def new_cached_primary_storage_tier_score_store(
    inner: MemoryPrimaryStorageTierScoreStore,
    ttl: int,
    clock: Clock,
) -> PrimaryStorageTierScoreStore:
    return CachedPrimaryStorageTierScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryStorageTierScoreQuery:
    """Selects primary storage tier scores. Empty fields match all."""

    locale: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryStorageTierScore) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryStorageTierScore]) -> list[PrimaryStorageTierScore]:
        matched: list[PrimaryStorageTierScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_storage_tier_scores(
    store: PrimaryStorageTierScoreStore,
    query: PrimaryStorageTierScoreQuery,
) -> list[PrimaryStorageTierScore]:
    return query.apply(store.list())


@dataclass
class PrimaryStorageTierScoreView:
    """How screens and exports show a primary storage tier score."""

    code: str
    name: str
    owner_id: str
    contact_email_text: str
    row_count_text: str
    limit_text: str
    locale: str
    region: str
    score_text: str
    status_label: str


def to_primary_storage_tier_score_view(item: PrimaryStorageTierScore) -> PrimaryStorageTierScoreView:
    return PrimaryStorageTierScoreView(
        code=item.code,
        name=item.name,
        owner_id=item.owner_id,
        contact_email_text=item.contact_email,
        row_count_text=str(item.row_count),
        limit_text=str(item.limit),
        locale=truncate(item.locale, 40),
        region=item.region,
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_storage_tier_score_views(items: list[PrimaryStorageTierScore]) -> list[PrimaryStorageTierScoreView]:
    views: list[PrimaryStorageTierScoreView] = []
    for item in items:
        views.append(to_primary_storage_tier_score_view(item))
    return views


def sum_primary_storage_tier_score_view(view: PrimaryStorageTierScoreView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_limit = int(view.limit_text)
    parsed_score = float(view.score_text)
    return float(parsed_row_count) + float(parsed_limit) + parsed_score


@dataclass
class PrimaryStorageTierScoreReport:
    """Totals of primary storage tier scores by locale."""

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


def build_primary_storage_tier_score_report(
    title: str,
    items: list[PrimaryStorageTierScore],
    clock: Clock,
) -> PrimaryStorageTierScoreReport:
    groups: dict[str, list[PrimaryStorageTierScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryStorageTierScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return PrimaryStorageTierScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryStorageTierScoreCoordinator:
    """Moves primary storage tier scores through their life cycle and keeps a journal of what it did."""

    store: PrimaryStorageTierScoreStore
    validator: PrimaryStorageTierScoreValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary storage tier score {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryStorageTierScoreStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary storage tier score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryStorageTierScoreStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_primary_storage_tier_score_coordinator(
    store: PrimaryStorageTierScoreStore,
    clock: Clock,
) -> PrimaryStorageTierScoreCoordinator:
    return PrimaryStorageTierScoreCoordinator(
        store=store,
        validator=default_primary_storage_tier_score_validator(),
        clock=clock,
        journal=[],
    )


def normalize_primary_storage_tier_score_code(code: str) -> str:
    """Puts a primary storage tier score code in its canonical PSTS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PSTS-"):
        return clean
    return f"PSTS-{clean.replace(' ', '-')}"


def primary_storage_tier_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_primary_storage_tier_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-storage-tier-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
