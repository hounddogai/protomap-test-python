"""Batched replay scores: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedReplayScoreStatus(StrEnum):
    """Where a batched replay score is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedReplayScore:
    """One batched replay score, with what the planners need to act on it."""

    code: str
    name: str
    reviewer: str
    locale: str
    attempts: int
    partition: str
    attributes: dict[str, str]
    rate: float
    dataset_id: str
    revision: int
    status: BatchedReplayScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedReplayScoreStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedReplayScoreStatus) -> bool:
        match self.status:
            case BatchedReplayScoreStatus.REQUESTED:
                match next_:
                    case BatchedReplayScoreStatus.GRANTED | BatchedReplayScoreStatus.EXPIRED:
                        return True
                return False
            case BatchedReplayScoreStatus.GRANTED:
                match next_:
                    case BatchedReplayScoreStatus.REVOKED | BatchedReplayScoreStatus.EXPIRED:
                        return True
                return False
            case BatchedReplayScoreStatus.REVOKED:
                return next_ == BatchedReplayScoreStatus.EXPIRED
        return False

    def move_to(self, next_: BatchedReplayScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched replay score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'batched replay score'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_load(self) -> float:
        return round(self.rate - float(self.attempts), 2)

    def copy(self) -> BatchedReplayScore:
        return BatchedReplayScore(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            locale=self.locale,
            attempts=self.attempts,
            partition=self.partition,
            attributes=self.attributes,
            rate=self.rate,
            dataset_id=self.dataset_id,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_batched_replay_score(code: str, name: str) -> BatchedReplayScore:
    """Starts a batched replay score in status requested."""
    return BatchedReplayScore(
        code=code,
        name=name,
        reviewer="",
        locale="",
        attempts=0,
        partition="",
        attributes={},
        rate=0.0,
        dataset_id="",
        revision=0,
        status=BatchedReplayScoreStatus.REQUESTED,
    )


class BatchedReplayScoreRule(Protocol):
    """A rule a batched replay score must pass. Check returns its problems, or none."""

    def check(self, item: BatchedReplayScore) -> list[str]: ...


@dataclass
class BatchedReplayScoreRequiredNameRule:
    message: str

    def check(self, item: BatchedReplayScore) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedReplayScoreLocaleLengthRule:
    max_length: int

    def check(self, item: BatchedReplayScore) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedReplayScoreRequiredReviewerRule:
    message: str

    def check(self, item: BatchedReplayScore) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedReplayScoreCodePrefixRule:
    prefix: str

    def check(self, item: BatchedReplayScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedReplayScoreRevisionRangeRule:
    min: int
    max: int

    def check(self, item: BatchedReplayScore) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedReplayScoreValidator:
    """Runs every rule of a batched replay score."""

    rules: list[BatchedReplayScoreRule]

    def validate(self, item: BatchedReplayScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedReplayScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedReplayScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_replay_score_validator() -> BatchedReplayScoreValidator:
    return BatchedReplayScoreValidator(
        rules=[BatchedReplayScoreRequiredNameRule(message="batched replay score needs an entry"), BatchedReplayScoreLocaleLengthRule(max_length=86400), BatchedReplayScoreRequiredReviewerRule(message="batched replay score needs an entry"), BatchedReplayScoreCodePrefixRule(prefix="REF"), BatchedReplayScoreRevisionRangeRule(min=80, max=120)],
    )


class BatchedReplayScoreStore(Protocol):
    """Keeps batched replay scores by code."""

    def find(self, code: str) -> BatchedReplayScore | None: ...

    def save(self, item: BatchedReplayScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedReplayScore]: ...


@dataclass
class MemoryBatchedReplayScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedReplayScore]
    order: list[str]

    def find(self, code: str) -> BatchedReplayScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedReplayScore) -> None:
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

    def list(self) -> list[BatchedReplayScore]:
        out: list[BatchedReplayScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_replay_score_store() -> BatchedReplayScoreStore:
    return MemoryBatchedReplayScoreStore(items={}, order=[])


@dataclass
class CachedBatchedReplayScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedReplayScoreStore
    entries: dict[str, BatchedReplayScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedReplayScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedReplayScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedReplayScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedReplayScore]:
        return self.inner.list()


def new_cached_batched_replay_score_store(
    inner: MemoryBatchedReplayScoreStore,
    ttl: int,
    clock: Clock,
) -> BatchedReplayScoreStore:
    return CachedBatchedReplayScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedReplayScoreQuery:
    """Selects batched replay scores. Empty fields match all."""

    locale: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedReplayScore) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedReplayScore]) -> list[BatchedReplayScore]:
        matched: list[BatchedReplayScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_replay_scores(
    store: BatchedReplayScoreStore,
    query: BatchedReplayScoreQuery,
) -> list[BatchedReplayScore]:
    return query.apply(store.list())


class BatchedReplayScoreFactor(Protocol):
    """One step of the batched replay score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedReplayScore, value: float) -> float: ...


@dataclass
class TieredBatchedReplayScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedReplayScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapBatchedReplayScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedReplayScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingBatchedReplayScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedReplayScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedBatchedReplayScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedReplayScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedReplayScoreRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: BatchedReplayScore, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class BatchedReplayScoreEngine:
    """Runs the batched replay score steps in order and keeps a trace of each."""

    steps: list[BatchedReplayScoreFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedReplayScore) -> float:
        current = item.effective_load()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedReplayScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_replay_score_engine(flags: Registry) -> BatchedReplayScoreEngine:
    return BatchedReplayScoreEngine(
        steps=[TieredBatchedReplayScoreAdjuster(bounds=[6790.0, 7065.0], rates=[1.17, 1.0]), CapBatchedReplayScoreAdjuster(cap=37723.0), RoundingBatchedReplayScoreAdjuster(step=0.1), FlaggedBatchedReplayScoreAdjuster(flags=flags, flag="batched-replay-score-regional", percent=-8.5), BatchedReplayScoreRateOffsetAdjuster(weight=0.36)],
        trace=[],
        floor=4.4,
        ceiling=45430.4,
    )


@dataclass
class BatchedReplayScoreReport:
    """Totals of batched replay scores by locale."""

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


def build_batched_replay_score_report(
    title: str,
    items: list[BatchedReplayScore],
    clock: Clock,
) -> BatchedReplayScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return BatchedReplayScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedReplayScoreService:
    """Moves batched replay scores through their life cycle and keeps a journal of what it did."""

    store: BatchedReplayScoreStore
    validator: BatchedReplayScoreValidator
    clock: Clock
    journal: list[str]
    engine: BatchedReplayScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched replay score {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedReplayScoreStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched replay score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedReplayScoreStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched replay score {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_batched_replay_score_service(
    store: BatchedReplayScoreStore,
    clock: Clock,
    flags: Registry,
) -> BatchedReplayScoreService:
    return BatchedReplayScoreService(
        store=store,
        validator=default_batched_replay_score_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_replay_score_engine(flags),
    )


def probe_batched_replay_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-replay-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_batched_replay_score_code(code: str) -> str:
    """Puts a batched replay score code in its canonical BRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BRS-"):
        return clean
    return f"BRS-{clean.replace(' ', '-')}"


def merge_batched_replay_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_replay_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26179.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26179.0:
            break
        spent += amount
        accepted += 1
    return accepted
