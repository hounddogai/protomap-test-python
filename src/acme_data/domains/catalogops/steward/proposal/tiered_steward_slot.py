"""Tiered steward slots: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class TieredStewardSlotStatus(StrEnum):
    """Where a tiered steward slot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredStewardSlot:
    """A tiered steward slot. Its code is unique within a tenant."""

    code: str
    title: str
    archived: bool
    timezone: str
    discount: float
    tags: list[str]
    phone: str
    visible: bool
    score: float
    name: str
    owner_team: str
    status: TieredStewardSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredStewardSlotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredStewardSlotStatus) -> bool:
        match self.status:
            case TieredStewardSlotStatus.CREATED:
                return next_ == TieredStewardSlotStatus.RETIRED
            case TieredStewardSlotStatus.VALIDATED:
                match next_:
                    case TieredStewardSlotStatus.PUBLISHED | TieredStewardSlotStatus.RETIRED:
                        return True
                return False
            case TieredStewardSlotStatus.PUBLISHED:
                return next_ == TieredStewardSlotStatus.RETIRED
        return False

    def move_to(self, next_: TieredStewardSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered steward slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_value(self) -> float:
        return round(self.discount + self.score, 2)

    def copy(self) -> TieredStewardSlot:
        return TieredStewardSlot(
            code=self.code,
            title=self.title,
            archived=self.archived,
            timezone=self.timezone,
            discount=self.discount,
            tags=self.tags,
            phone=self.phone,
            visible=self.visible,
            score=self.score,
            name=self.name,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_tiered_steward_slot(code: str, title: str) -> TieredStewardSlot:
    """Starts a tiered steward slot in status created."""
    return TieredStewardSlot(
        code=code,
        title=title,
        archived=False,
        timezone="",
        discount=0.0,
        tags=[],
        phone="",
        visible=False,
        score=0.0,
        name="",
        owner_team="",
        status=TieredStewardSlotStatus.CREATED,
    )


class TieredStewardSlotRule(Protocol):
    """A rule a tiered steward slot must pass. Check returns its problems, or none."""

    def check(self, item: TieredStewardSlot) -> list[str]: ...


@dataclass
class TieredStewardSlotDiscountRangeRule:
    min: float
    max: float

    def check(self, item: TieredStewardSlot) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class TieredStewardSlotAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: TieredStewardSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is too long"]
        return []


@dataclass
class TieredStewardSlotTitleLengthRule:
    max_length: int

    def check(self, item: TieredStewardSlot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredStewardSlotScoreRangeRule:
    min: float
    max: float

    def check(self, item: TieredStewardSlot) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredStewardSlotRequiredPhoneRule:
    message: str

    def check(self, item: TieredStewardSlot) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredStewardSlotTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: TieredStewardSlot) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class TieredStewardSlotValidator:
    """Runs every rule of a tiered steward slot."""

    rules: list[TieredStewardSlotRule]

    def validate(self, item: TieredStewardSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredStewardSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredStewardSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_steward_slot_validator() -> TieredStewardSlotValidator:
    return TieredStewardSlotValidator(
        rules=[TieredStewardSlotDiscountRangeRule(min=8.9, max=2025.0), TieredStewardSlotAllowedOwnerTeamRule(allowed=[]), TieredStewardSlotTitleLengthRule(max_length=86400), TieredStewardSlotScoreRangeRule(min=8.9, max=4849.2), TieredStewardSlotRequiredPhoneRule(message="tiered steward slot needs an entry"), TieredStewardSlotTagsLimitRule(max_count=32, banned=["lenient", "tiered"])],
    )


class TieredStewardSlotStore(Protocol):
    """Keeps tiered steward slots by code."""

    def find(self, code: str) -> TieredStewardSlot | None: ...

    def save(self, item: TieredStewardSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredStewardSlot]: ...


@dataclass
class MemoryTieredStewardSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredStewardSlot]
    order: list[str]

    def find(self, code: str) -> TieredStewardSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredStewardSlot) -> None:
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

    def list(self) -> list[TieredStewardSlot]:
        out: list[TieredStewardSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_steward_slot_store() -> TieredStewardSlotStore:
    return MemoryTieredStewardSlotStore(items={}, order=[])


@dataclass
class CachedTieredStewardSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredStewardSlotStore
    entries: dict[str, TieredStewardSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredStewardSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredStewardSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredStewardSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredStewardSlot]:
        return self.inner.list()


def new_cached_tiered_steward_slot_store(
    inner: MemoryTieredStewardSlotStore,
    ttl: int,
    clock: Clock,
) -> TieredStewardSlotStore:
    return CachedTieredStewardSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TieredStewardSlotQuery:
    """Selects tiered steward slots. Empty fields match all."""

    owner_team: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredStewardSlot) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredStewardSlot]) -> list[TieredStewardSlot]:
        matched: list[TieredStewardSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_steward_slots(
    store: TieredStewardSlotStore,
    query: TieredStewardSlotQuery,
) -> list[TieredStewardSlot]:
    return query.apply(store.list())


@dataclass
class TieredStewardSlotView:
    """How screens and exports show a tiered steward slot."""

    code: str
    title: str
    archived: str
    timezone_text: str
    discount: str
    phone: str
    visible: str
    score_text: str
    name: str
    owner_team: str
    status_label: str


def to_tiered_steward_slot_view(item: TieredStewardSlot) -> TieredStewardSlotView:
    return TieredStewardSlotView(
        code=item.code,
        title=item.title,
        archived=f"{item.archived}",
        timezone_text=item.timezone,
        discount=format(item.discount, ".2f"),
        phone=truncate(item.phone, 64),
        visible=f"{item.visible}",
        score_text=format(item.score, ".2f"),
        name=item.name,
        owner_team=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_steward_slot_views(items: list[TieredStewardSlot]) -> list[TieredStewardSlotView]:
    views: list[TieredStewardSlotView] = []
    for item in items:
        views.append(to_tiered_steward_slot_view(item))
    return views


def sum_tiered_steward_slot_view(view: TieredStewardSlotView) -> float:
    parsed_discount = float(view.discount)
    parsed_score = float(view.score_text)
    return parsed_discount + parsed_score


@dataclass
class TieredStewardSlotDesk:
    """Moves tiered steward slots through their life cycle and keeps a journal of what it did."""

    store: TieredStewardSlotStore
    validator: TieredStewardSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered steward slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredStewardSlotStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered steward slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredStewardSlotStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_tiered_steward_slot_desk(store: TieredStewardSlotStore, clock: Clock) -> TieredStewardSlotDesk:
    return TieredStewardSlotDesk(
        store=store,
        validator=default_tiered_steward_slot_validator(),
        clock=clock,
        journal=[],
    )


def tiered_steward_slot_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def tiered_steward_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97850.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97850.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_tiered_steward_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_tiered_steward_slot(score: float) -> str:
    """Names the band a tiered steward slot score falls in."""
    if score < 29.1:
        return "elevated"
    if score < 33.7:
        return "watch"
    if score < 67.1:
        return "critical"
    return "minimal"
