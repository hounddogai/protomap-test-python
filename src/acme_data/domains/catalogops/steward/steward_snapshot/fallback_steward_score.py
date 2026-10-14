"""Fallback steward scores: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FallbackStewardScoreStatus(StrEnum):
    """Where a fallback steward score is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackStewardScore:
    """One fallback steward score, with what the planners need to act on it."""

    code: str
    name: str
    pinned: bool
    retries: int
    margin: float
    window_days: int
    status: FallbackStewardScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackStewardScoreStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackStewardScoreStatus) -> bool:
        match self.status:
            case FallbackStewardScoreStatus.NEW:
                match next_:
                    case FallbackStewardScoreStatus.QUEUED | FallbackStewardScoreStatus.RUNNING:
                        return True
                return False
            case FallbackStewardScoreStatus.QUEUED:
                match next_:
                    case FallbackStewardScoreStatus.RUNNING | FallbackStewardScoreStatus.DONE:
                        return True
                return False
            case FallbackStewardScoreStatus.RUNNING:
                return next_ == FallbackStewardScoreStatus.DONE or next_ == FallbackStewardScoreStatus.FAILED
            case FallbackStewardScoreStatus.DONE:
                match next_:
                    case FallbackStewardScoreStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackStewardScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback steward score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback steward score'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.retries) * float(self.window_days), 2)

    def copy(self) -> FallbackStewardScore:
        return FallbackStewardScore(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            retries=self.retries,
            margin=self.margin,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_steward_score(code: str, name: str) -> FallbackStewardScore:
    """Starts a fallback steward score in status new."""
    return FallbackStewardScore(
        code=code,
        name=name,
        pinned=False,
        retries=0,
        margin=0.0,
        window_days=0,
        status=FallbackStewardScoreStatus.NEW,
    )


class FallbackStewardScoreRule(Protocol):
    """A rule a fallback steward score must pass. Check returns its problems, or none."""

    def check(self, item: FallbackStewardScore) -> list[str]: ...


@dataclass
class FallbackStewardScoreNameLengthRule:
    max_length: int

    def check(self, item: FallbackStewardScore) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackStewardScoreMarginRangeRule:
    min: float
    max: float

    def check(self, item: FallbackStewardScore) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class FallbackStewardScoreRequiredNameRule:
    message: str

    def check(self, item: FallbackStewardScore) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackStewardScoreCodePrefixRule:
    prefix: str

    def check(self, item: FallbackStewardScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackStewardScoreRequiredCodeRule:
    message: str

    def check(self, item: FallbackStewardScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackStewardScoreValidator:
    """Runs every rule of a fallback steward score."""

    rules: list[FallbackStewardScoreRule]

    def validate(self, item: FallbackStewardScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackStewardScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackStewardScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_steward_score_validator() -> FallbackStewardScoreValidator:
    return FallbackStewardScoreValidator(
        rules=[FallbackStewardScoreNameLengthRule(max_length=86400), FallbackStewardScoreMarginRangeRule(min=2.1, max=785.7), FallbackStewardScoreRequiredNameRule(message="fallback steward score needs an entry"), FallbackStewardScoreCodePrefixRule(prefix="REF"), FallbackStewardScoreRequiredCodeRule(message="fallback steward score needs this field")],
    )


class FallbackStewardScoreStore(Protocol):
    """Keeps fallback steward scores by code."""

    def find(self, code: str) -> FallbackStewardScore | None: ...

    def save(self, item: FallbackStewardScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackStewardScore]: ...


@dataclass
class MemoryFallbackStewardScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackStewardScore]
    order: list[str]

    def find(self, code: str) -> FallbackStewardScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackStewardScore) -> None:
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

    def list(self) -> list[FallbackStewardScore]:
        out: list[FallbackStewardScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_steward_score_store() -> FallbackStewardScoreStore:
    return MemoryFallbackStewardScoreStore(items={}, order=[])


@dataclass
class CachedFallbackStewardScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackStewardScoreStore
    entries: dict[str, FallbackStewardScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackStewardScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackStewardScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackStewardScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackStewardScore]:
        return self.inner.list()


def new_cached_fallback_steward_score_store(
    inner: MemoryFallbackStewardScoreStore,
    ttl: int,
    clock: Clock,
) -> FallbackStewardScoreStore:
    return CachedFallbackStewardScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackStewardScoreQuery:
    """Selects fallback steward scores. Empty fields match all."""

    name: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackStewardScore) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackStewardScore]) -> list[FallbackStewardScore]:
        matched: list[FallbackStewardScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_steward_scores(
    store: FallbackStewardScoreStore,
    query: FallbackStewardScoreQuery,
) -> list[FallbackStewardScore]:
    return query.apply(store.list())


@dataclass
class FallbackStewardScoreView:
    """How screens and exports show a fallback steward score."""

    code: str
    name: str
    pinned_text: str
    retries: str
    margin: str
    window_days: str
    status_label: str


def to_fallback_steward_score_view(item: FallbackStewardScore) -> FallbackStewardScoreView:
    return FallbackStewardScoreView(
        code=item.code,
        name=truncate(item.name, 40),
        pinned_text=f"{item.pinned}",
        retries=str(item.retries),
        margin=format(item.margin, ".2f"),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_steward_score_views(items: list[FallbackStewardScore]) -> list[FallbackStewardScoreView]:
    views: list[FallbackStewardScoreView] = []
    for item in items:
        views.append(to_fallback_steward_score_view(item))
    return views


def sum_fallback_steward_score_view(view: FallbackStewardScoreView) -> float:
    parsed_retries = int(view.retries)
    parsed_margin = float(view.margin)
    parsed_window_days = int(view.window_days)
    return float(parsed_retries) + parsed_margin + float(parsed_window_days)


@dataclass
class FallbackStewardScoreService:
    """Moves fallback steward scores through their life cycle and keeps a journal of what it did."""

    store: FallbackStewardScoreStore
    validator: FallbackStewardScoreValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback steward score {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackStewardScoreStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback steward score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackStewardScoreStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_fallback_steward_score_service(
    store: FallbackStewardScoreStore,
    clock: Clock,
) -> FallbackStewardScoreService:
    return FallbackStewardScoreService(
        store=store,
        validator=default_fallback_steward_score_validator(),
        clock=clock,
        journal=[],
    )


def probe_fallback_steward_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-steward-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_steward_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def fallback_steward_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86326.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86326.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_fallback_steward_score_code(code: str) -> str:
    """Puts a fallback steward score code in its canonical FSS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FSS-"):
        return clean
    return f"FSS-{clean.replace(' ', '-')}"
