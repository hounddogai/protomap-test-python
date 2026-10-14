"""Regional query plan scores: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalQueryPlanScoreStatus(StrEnum):
    """Where a regional query plan score is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalQueryPlanScore:
    """A regional query plan score. Its code is unique within a tenant."""

    code: str
    name: str
    job_id: str
    reviewer: str
    country: str
    partition: str
    quantity: int
    status: RegionalQueryPlanScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalQueryPlanScoreStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalQueryPlanScoreStatus) -> bool:
        match self.status:
            case RegionalQueryPlanScoreStatus.REQUESTED:
                match next_:
                    case RegionalQueryPlanScoreStatus.REVOKED | RegionalQueryPlanScoreStatus.EXPIRED:
                        return True
                return False
            case RegionalQueryPlanScoreStatus.GRANTED:
                return next_ == RegionalQueryPlanScoreStatus.REVOKED
            case RegionalQueryPlanScoreStatus.REVOKED:
                return next_ == RegionalQueryPlanScoreStatus.EXPIRED
        return False

    def move_to(self, next_: RegionalQueryPlanScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional query plan score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional query plan score'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> RegionalQueryPlanScore:
        return RegionalQueryPlanScore(
            code=self.code,
            name=self.name,
            job_id=self.job_id,
            reviewer=self.reviewer,
            country=self.country,
            partition=self.partition,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_regional_query_plan_score(code: str, name: str) -> RegionalQueryPlanScore:
    """Starts a regional query plan score in status requested."""
    return RegionalQueryPlanScore(
        code=code,
        name=name,
        job_id="",
        reviewer="",
        country="",
        partition="",
        quantity=0,
        status=RegionalQueryPlanScoreStatus.REQUESTED,
    )


class RegionalQueryPlanScoreRule(Protocol):
    """A rule a regional query plan score must pass. Check returns its problems, or none."""

    def check(self, item: RegionalQueryPlanScore) -> list[str]: ...


@dataclass
class RegionalQueryPlanScoreAllowedCountryRule:
    allowed: list[str]

    def check(self, item: RegionalQueryPlanScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is expired"]
        return []


@dataclass
class RegionalQueryPlanScoreCodeLengthRule:
    max_length: int

    def check(self, item: RegionalQueryPlanScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalQueryPlanScoreReviewerLengthRule:
    max_length: int

    def check(self, item: RegionalQueryPlanScore) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalQueryPlanScoreRequiredNameRule:
    message: str

    def check(self, item: RegionalQueryPlanScore) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalQueryPlanScoreQuantityRangeRule:
    min: int
    max: int

    def check(self, item: RegionalQueryPlanScore) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class RegionalQueryPlanScoreValidator:
    """Runs every rule of a regional query plan score."""

    rules: list[RegionalQueryPlanScoreRule]

    def validate(self, item: RegionalQueryPlanScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalQueryPlanScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalQueryPlanScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_query_plan_score_validator() -> RegionalQueryPlanScoreValidator:
    return RegionalQueryPlanScoreValidator(
        rules=[RegionalQueryPlanScoreAllowedCountryRule(allowed=["legacy", "lenient"]), RegionalQueryPlanScoreCodeLengthRule(max_length=1000), RegionalQueryPlanScoreReviewerLengthRule(max_length=1000), RegionalQueryPlanScoreRequiredNameRule(message="regional query plan score needs this field"), RegionalQueryPlanScoreQuantityRangeRule(min=120, max=3600)],
    )


class RegionalQueryPlanScoreStore(Protocol):
    """Keeps regional query plan scores by code."""

    def find(self, code: str) -> RegionalQueryPlanScore | None: ...

    def save(self, item: RegionalQueryPlanScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalQueryPlanScore]: ...


@dataclass
class MemoryRegionalQueryPlanScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalQueryPlanScore]
    order: list[str]

    def find(self, code: str) -> RegionalQueryPlanScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalQueryPlanScore) -> None:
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

    def list(self) -> list[RegionalQueryPlanScore]:
        out: list[RegionalQueryPlanScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_query_plan_score_store() -> RegionalQueryPlanScoreStore:
    return MemoryRegionalQueryPlanScoreStore(items={}, order=[])


@dataclass
class CachedRegionalQueryPlanScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalQueryPlanScoreStore
    entries: dict[str, RegionalQueryPlanScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalQueryPlanScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalQueryPlanScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalQueryPlanScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalQueryPlanScore]:
        return self.inner.list()


def new_cached_regional_query_plan_score_store(
    inner: MemoryRegionalQueryPlanScoreStore,
    ttl: int,
    clock: Clock,
) -> RegionalQueryPlanScoreStore:
    return CachedRegionalQueryPlanScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalQueryPlanScoreQuery:
    """Selects regional query plan scores. Empty fields match all."""

    country: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalQueryPlanScore) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalQueryPlanScore]) -> list[RegionalQueryPlanScore]:
        matched: list[RegionalQueryPlanScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_query_plan_scores(
    store: RegionalQueryPlanScoreStore,
    query: RegionalQueryPlanScoreQuery,
) -> list[RegionalQueryPlanScore]:
    return query.apply(store.list())


@dataclass
class RegionalQueryPlanScoreView:
    """How screens and exports show a regional query plan score."""

    code_text: str
    name_text: str
    job_id: str
    reviewer_text: str
    country: str
    partition: str
    quantity: str
    status_label: str


def to_regional_query_plan_score_view(item: RegionalQueryPlanScore) -> RegionalQueryPlanScoreView:
    return RegionalQueryPlanScoreView(
        code_text=item.code,
        name_text=item.name,
        job_id=item.job_id,
        reviewer_text=item.reviewer,
        country=truncate(item.country, 64),
        partition=truncate(item.partition, 120),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_regional_query_plan_score_views(items: list[RegionalQueryPlanScore]) -> list[RegionalQueryPlanScoreView]:
    views: list[RegionalQueryPlanScoreView] = []
    for item in items:
        views.append(to_regional_query_plan_score_view(item))
    return views


def sum_regional_query_plan_score_view(view: RegionalQueryPlanScoreView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


@dataclass
class RegionalQueryPlanScoreManager:
    """Moves regional query plan scores through their life cycle and keeps a journal of what it did."""

    store: RegionalQueryPlanScoreStore
    validator: RegionalQueryPlanScoreValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional query plan score {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalQueryPlanScoreStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional query plan score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalQueryPlanScoreStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_regional_query_plan_score_manager(
    store: RegionalQueryPlanScoreStore,
    clock: Clock,
) -> RegionalQueryPlanScoreManager:
    return RegionalQueryPlanScoreManager(
        store=store,
        validator=default_regional_query_plan_score_validator(),
        clock=clock,
        journal=[],
    )


def classify_regional_query_plan_score(score: float) -> str:
    """Names the band a regional query plan score score falls in."""
    if score < 82.5:
        return "critical"
    if score < 84.6:
        return "minimal"
    return "medium"


def probe_regional_query_plan_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-query-plan-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_regional_query_plan_score_code(code: str) -> str:
    """Puts a regional query plan score code in its canonical RQPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RQPS-"):
        return clean
    return f"RQPS-{clean.replace(' ', '-')}"


def regional_query_plan_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63088.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63088.0:
            break
        spent += amount
        accepted += 1
    return accepted
