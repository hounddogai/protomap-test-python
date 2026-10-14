"""Lenient topic claims: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LenientTopicClaimStatus(StrEnum):
    """Where a lenient topic claim is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientTopicClaim:
    """One lenient topic claim, with what the planners need to act on it."""

    code: str
    title: str
    summary: str
    label: str
    margin: float
    quantity: int
    score: float
    external_ref: str
    region: str
    status: LenientTopicClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientTopicClaimStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientTopicClaimStatus) -> bool:
        match self.status:
            case LenientTopicClaimStatus.CREATED:
                match next_:
                    case LenientTopicClaimStatus.VALIDATED | LenientTopicClaimStatus.RETIRED:
                        return True
                return False
            case LenientTopicClaimStatus.VALIDATED:
                match next_:
                    case LenientTopicClaimStatus.PUBLISHED | LenientTopicClaimStatus.RETIRED:
                        return True
                return False
            case LenientTopicClaimStatus.PUBLISHED:
                match next_:
                    case LenientTopicClaimStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientTopicClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient topic claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'lenient topic claim'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.quantity) + self.score, 2)

    def copy(self) -> LenientTopicClaim:
        return LenientTopicClaim(
            code=self.code,
            title=self.title,
            summary=self.summary,
            label=self.label,
            margin=self.margin,
            quantity=self.quantity,
            score=self.score,
            external_ref=self.external_ref,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_lenient_topic_claim(code: str, title: str) -> LenientTopicClaim:
    """Starts a lenient topic claim in status created."""
    return LenientTopicClaim(
        code=code,
        title=title,
        summary="",
        label="",
        margin=0.0,
        quantity=0,
        score=0.0,
        external_ref="",
        region="",
        status=LenientTopicClaimStatus.CREATED,
    )


class LenientTopicClaimRule(Protocol):
    """A rule a lenient topic claim must pass. Check returns its problems, or none."""

    def check(self, item: LenientTopicClaim) -> list[str]: ...


@dataclass
class LenientTopicClaimCodePrefixRule:
    prefix: str

    def check(self, item: LenientTopicClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientTopicClaimScoreRangeRule:
    min: float
    max: float

    def check(self, item: LenientTopicClaim) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class LenientTopicClaimQuantityRangeRule:
    min: int
    max: int

    def check(self, item: LenientTopicClaim) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientTopicClaimRequiredCodeRule:
    message: str

    def check(self, item: LenientTopicClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientTopicClaimAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: LenientTopicClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is missing"]
        return []


@dataclass
class LenientTopicClaimValidator:
    """Runs every rule of a lenient topic claim."""

    rules: list[LenientTopicClaimRule]

    def validate(self, item: LenientTopicClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientTopicClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientTopicClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_topic_claim_validator() -> LenientTopicClaimValidator:
    return LenientTopicClaimValidator(
        rules=[LenientTopicClaimCodePrefixRule(prefix="Q"), LenientTopicClaimScoreRangeRule(min=8.0, max=120.7), LenientTopicClaimQuantityRangeRule(min=32, max=1000), LenientTopicClaimRequiredCodeRule(message="lenient topic claim needs a value"), LenientTopicClaimAllowedExternalRefRule(allowed=[])],
    )


class LenientTopicClaimStore(Protocol):
    """Keeps lenient topic claims by code."""

    def find(self, code: str) -> LenientTopicClaim | None: ...

    def save(self, item: LenientTopicClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientTopicClaim]: ...


@dataclass
class MemoryLenientTopicClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientTopicClaim]
    order: list[str]

    def find(self, code: str) -> LenientTopicClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientTopicClaim) -> None:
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

    def list(self) -> list[LenientTopicClaim]:
        out: list[LenientTopicClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_topic_claim_store() -> LenientTopicClaimStore:
    return MemoryLenientTopicClaimStore(items={}, order=[])


@dataclass
class CachedLenientTopicClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientTopicClaimStore
    entries: dict[str, LenientTopicClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientTopicClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientTopicClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientTopicClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientTopicClaim]:
        return self.inner.list()


def new_cached_lenient_topic_claim_store(
    inner: MemoryLenientTopicClaimStore,
    ttl: int,
    clock: Clock,
) -> LenientTopicClaimStore:
    return CachedLenientTopicClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class LenientTopicClaimQuery:
    """Selects lenient topic claims. Empty fields match all."""

    region: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientTopicClaim) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientTopicClaim]) -> list[LenientTopicClaim]:
        matched: list[LenientTopicClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_topic_claims(
    store: LenientTopicClaimStore,
    query: LenientTopicClaimQuery,
) -> list[LenientTopicClaim]:
    return query.apply(store.list())


@dataclass
class LenientTopicClaimView:
    """How screens and exports show a lenient topic claim."""

    code_text: str
    title_text: str
    summary: str
    label: str
    margin: str
    quantity: str
    score: str
    external_ref: str
    region: str
    status_label: str


def to_lenient_topic_claim_view(item: LenientTopicClaim) -> LenientTopicClaimView:
    return LenientTopicClaimView(
        code_text=item.code,
        title_text=truncate(item.title, 120),
        summary=truncate(item.summary, 64),
        label=truncate(item.label, 64),
        margin=format(item.margin, ".2f"),
        quantity=str(item.quantity),
        score=format(item.score, ".2f"),
        external_ref=item.external_ref,
        region=truncate(item.region, 80),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_topic_claim_views(items: list[LenientTopicClaim]) -> list[LenientTopicClaimView]:
    views: list[LenientTopicClaimView] = []
    for item in items:
        views.append(to_lenient_topic_claim_view(item))
    return views


def sum_lenient_topic_claim_view(view: LenientTopicClaimView) -> float:
    parsed_margin = float(view.margin)
    parsed_quantity = int(view.quantity)
    parsed_score = float(view.score)
    return parsed_margin + float(parsed_quantity) + parsed_score


@dataclass
class LenientTopicClaimManager:
    """Moves lenient topic claims through their life cycle and keeps a journal of what it did."""

    store: LenientTopicClaimStore
    validator: LenientTopicClaimValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient topic claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientTopicClaimStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient topic claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientTopicClaimStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_lenient_topic_claim_manager(store: LenientTopicClaimStore, clock: Clock) -> LenientTopicClaimManager:
    return LenientTopicClaimManager(
        store=store,
        validator=default_lenient_topic_claim_validator(),
        clock=clock,
        journal=[],
    )


def probe_lenient_topic_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-topic-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_topic_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_lenient_topic_claim(score: float) -> str:
    """Names the band a lenient topic claim score falls in."""
    if score < 52.3:
        return "elevated"
    if score < 60.9:
        return "watch"
    if score < 89.6:
        return "minimal"
    return "critical"
