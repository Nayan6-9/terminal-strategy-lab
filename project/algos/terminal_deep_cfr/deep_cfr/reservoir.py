"""Deterministic weighted reservoir buffers used by the Deep CFR traversal."""
from __future__ import annotations

import heapq
import random
from typing import Any, Iterable, Mapping

from .contracts import (
    ADVANTAGE_SAMPLE_SCHEMA,
    RESERVOIR_SNAPSHOT_SCHEMA,
    STRATEGY_SAMPLE_SCHEMA,
    ContractError,
    finite_float,
    sample_identity,
    sha256_json,
    validate_advantage_sample,
    validate_strategy_sample,
)


class WeightedReservoir(object):
    """A deterministic A-Res buffer where iteration weight controls retention.

    Each record's key is ``U ** (1 / iteration_weight)``.  Keeping the largest
    keys gives the standard weighted reservoir distribution without retaining
    an ever-growing traversal history.  A stable record identity resolves the
    astronomically rare equal-key case deterministically.
    """

    def __init__(self, capacity: int, seed: int, schema: str) -> None:
        if type(capacity) is not int or capacity < 1:
            raise ContractError("reservoir capacity must be a positive integer")
        if type(seed) is not int:
            raise ContractError("reservoir seed must be an integer")
        if schema not in (ADVANTAGE_SAMPLE_SCHEMA, STRATEGY_SAMPLE_SCHEMA):
            raise ContractError("unknown reservoir schema")
        self.capacity = capacity
        self.seed = seed
        self.schema = schema
        self._rng = random.Random(seed)
        self._heap = []  # min heap: (priority, identity, insertion, normalized record)
        self.seen = 0

    def _normalize(self, record: Mapping[str, Any]) -> dict[str, Any]:
        if self.schema == ADVANTAGE_SAMPLE_SCHEMA:
            return validate_advantage_sample(record)
        return validate_strategy_sample(record)

    def add(self, record: Mapping[str, Any]) -> bool:
        normalized = self._normalize(record)
        weight = finite_float(normalized["iteration_weight"], "iteration_weight")
        if weight <= 0.0:
            raise ContractError("iteration_weight must be positive")
        self.seen += 1
        # Random.random() can return zero.  The lower replacement preserves
        # A-Res semantics while avoiding log/zero corner cases.
        uniform = max(self._rng.random(), 1.0e-300)
        priority = uniform ** (1.0 / weight)
        identity = sample_identity(normalized)
        item = (priority, identity, self.seen, normalized)
        if len(self._heap) < self.capacity:
            heapq.heappush(self._heap, item)
            return True
        if item[:3] > self._heap[0][:3]:
            heapq.heapreplace(self._heap, item)
            return True
        return False

    def rows(self) -> list[dict[str, Any]]:
        return [dict(item[3]) for item in sorted(self._heap, key=lambda item: (item[1], item[2]))]

    def snapshot(self) -> dict[str, Any]:
        rows = []
        for priority, identity, insertion, record in sorted(self._heap, key=lambda item: (item[1], item[2])):
            item = dict(record)
            item["reservoir_priority"] = priority
            item["reservoir_insertion"] = insertion
            rows.append(item)
        result = {
            "schema": RESERVOIR_SNAPSHOT_SCHEMA,
            "record_schema": self.schema,
            "capacity": self.capacity,
            "seed": self.seed,
            "seen": self.seen,
            "rows": rows,
        }
        result["sha256"] = sha256_json(result)
        return result

    @classmethod
    def restore(cls, value: Mapping[str, Any]) -> "WeightedReservoir":
        if not isinstance(value, Mapping) or value.get("schema") != RESERVOIR_SNAPSHOT_SCHEMA:
            raise ContractError("not a Deep CFR reservoir snapshot")
        supplied = value.get("sha256")
        bare = dict(value)
        bare.pop("sha256", None)
        if supplied != sha256_json(bare):
            raise ContractError("reservoir snapshot checksum differs")
        reservoir = cls(value.get("capacity"), value.get("seed"), value.get("record_schema"))
        seen = value.get("seen")
        if type(seen) is not int or seen < 0:
            raise ContractError("reservoir seen count is invalid")
        rows = value.get("rows")
        if not isinstance(rows, list) or len(rows) > reservoir.capacity:
            raise ContractError("reservoir rows are invalid")
        heap = []
        for item in rows:
            if not isinstance(item, Mapping):
                raise ContractError("reservoir row is invalid")
            record = dict(item)
            priority = finite_float(record.pop("reservoir_priority", None), "reservoir_priority")
            insertion = record.pop("reservoir_insertion", None)
            if type(insertion) is not int or insertion < 1:
                raise ContractError("reservoir insertion is invalid")
            normalized = reservoir._normalize(record)
            heap.append((priority, sample_identity(normalized), insertion, normalized))
        heapq.heapify(heap)
        reservoir._heap = heap
        reservoir.seen = seen
        # Restore the RNG stream exactly by replaying the fixed number of draw
        # attempts.  No hidden global RNG is involved in collection.
        reservoir._rng = random.Random(reservoir.seed)
        for _ in range(seen):
            reservoir._rng.random()
        return reservoir


class AdvantageReservoir(WeightedReservoir):
    def __init__(self, capacity: int, seed: int) -> None:
        super().__init__(capacity, seed, ADVANTAGE_SAMPLE_SCHEMA)


class StrategyReservoir(WeightedReservoir):
    def __init__(self, capacity: int, seed: int) -> None:
        super().__init__(capacity, seed, STRATEGY_SAMPLE_SCHEMA)
