"""Small dependency-free Double DQN used by the terminal_dqn research branch.

The Q function is action-conditional rather than a fixed logit table: ``Q(s, a)``
is evaluated for every member of the finite legal candidate set.  The encoder is a
37 -> H tanh MLP; a linear head receives ``[encoder(s), action_features(a)]``.
That makes a dynamic, but bounded, legal action set possible without pretending
that candidate ordinal is a stable game action.

Replay WDL is deliberately isolated in ``train_auxiliary``.  It trains only the
encoder plus WDL/observed-action auxiliary heads and never writes the Q head or
creates a Bellman target.  Q learning exclusively calls ``DoubleDQNTrainer`` on
exact-transition rewards collected by the rollout module.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import tempfile
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple


FEATURE_SCHEMA = "terminal_dqn.state_action.v1"
STATE_DIM = 37
ACTION_DIM = 12
CHECKPOINT_SCHEMA = "terminal_dqn.checkpoint.v1"
EPS = 1.0e-12


class CheckpointError(RuntimeError):
    """A checkpoint is absent, malformed, incompatible, or not Q-trained."""


def _finite(value: object, default: float = 0.0, limit: float = 1.0e6) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return float(default)
    if not math.isfinite(out):
        return float(default)
    return max(-float(limit), min(float(limit), out))


def _clip(value: float, low: float = -100.0, high: float = 100.0) -> float:
    return max(low, min(high, _finite(value)))


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True).encode("utf-8")


def config_fingerprint(raw_config: object) -> str:
    """Stable fingerprint of the rule surface consumed by action legality and features.

    The engine normalizes the config before sending it to a bot: it adds some
    zero/default unit fields, drops presentation metadata, and serializes every
    number as a float.  Hashing the source JSON therefore rejects the exact
    checkpoint trained for that game.  Project both forms onto the normalized
    fields actually consumed by ``SimConfig`` and the rollout instead.
    """
    if not isinstance(raw_config, dict):
        return hashlib.sha256(_canonical_bytes(raw_config)).hexdigest()

    def number(value: object, default: float = 0.0) -> float:
        return max(0.0, _finite(value, default, 1.0e30))

    numeric_unit_fields = (
        "cost1", "cost2", "startHealth", "attackDamageWalker", "attackDamageTower",
        "attackRange", "shieldRange", "shieldPerUnit", "shieldBonusPerY", "speed",
        "selfDestructDamageWalker", "selfDestructDamageTower", "selfDestructRange",
        "selfDestructStepsRequired", "playerBreachDamage", "metalForBreach",
        "refundPercentage", "turnsRequiredToRemove", "generatesResource1",
        "generatesResource2",
    )
    units = []
    raw_units = raw_config.get("unitInformation", [])
    if not isinstance(raw_units, list):
        raw_units = []
    for index in range(6):
        raw = raw_units[index] if index < len(raw_units) and isinstance(raw_units[index], dict) else {}
        base = {field: number(raw.get(field, 1.0 if field == "turnsRequiredToRemove" else 0.0))
                for field in numeric_unit_fields}
        upgrade_raw = raw.get("upgrade", {})
        if not isinstance(upgrade_raw, dict):
            upgrade_raw = {}
        effective_upgrade = dict(base)
        for field in numeric_unit_fields:
            if field in ("cost1", "cost2"):
                effective_upgrade[field] = base[field] + number(upgrade_raw.get(field, 0.0))
            elif field in upgrade_raw:
                effective_upgrade[field] = number(upgrade_raw[field], base[field])
        units.append({
            "shorthand": str(raw.get("shorthand", "")),
            "base": base,
            "upgraded": effective_upgrade,
        })

    raw_resources = raw_config.get("resources", {})
    if not isinstance(raw_resources, dict):
        raw_resources = {}
    resource_defaults = {"turnIntervalForBitSchedule": 1.0}
    resource_fields = (
        "startingHP", "startingCores", "startingBits", "coresPerRound", "bitsPerRound",
        "maxBits", "bitDecayPerRound", "bitGrowthRate", "turnIntervalForBitSchedule",
    )
    resources = {
        field: number(raw_resources.get(field, resource_defaults.get(field, 0.0)),
                      resource_defaults.get(field, 0.0))
        for field in resource_fields
    }
    resources["turnIntervalForBitSchedule"] = max(
        1, int(resources["turnIntervalForBitSchedule"])
    )
    semantics = {"units": units, "resources": resources}
    return hashlib.sha256(_canonical_bytes(semantics)).hexdigest()


def _sigmoid(value: float) -> float:
    value = _clip(value, -40.0, 40.0)
    return 1.0 / (1.0 + math.exp(-value))


def _softmax(values: Sequence[float]) -> List[float]:
    if not values:
        return []
    peak = max(_finite(v, -1.0e6) for v in values)
    exp = [math.exp(_clip(_finite(v) - peak, -40.0, 40.0)) for v in values]
    total = max(EPS, sum(exp))
    return [v / total for v in exp]


def masked_argmax(values: Sequence[float], legal_mask: Sequence[bool]) -> int:
    """Argmax over legal actions only; illegal values can never be selected."""
    if len(values) != len(legal_mask):
        raise ValueError("values/mask length mismatch")
    best_index = -1
    best_value = -float("inf")
    for index, (value, legal) in enumerate(zip(values, legal_mask)):
        if not legal:
            continue
        clean = _finite(value, -1.0e6)
        if best_index < 0 or clean > best_value:
            best_value = clean
            best_index = index
    if best_index < 0:
        raise ValueError("empty legal action mask")
    return best_index


@dataclass
class Transition:
    """One exact-environment transition, expressed in the finite feature ABI."""

    state: List[float]
    action: List[float]
    reward: float
    next_state: List[float]
    next_actions: List[List[float]]
    done: bool
    episode_id: str
    turn: int
    action_key: str
    metadata: Dict[str, object]

    def as_dict(self) -> Dict[str, object]:
        return {
            "schema": "terminal_dqn.transition.v1",
            "state": list(self.state), "action": list(self.action),
            "reward": _finite(self.reward), "next_state": list(self.next_state),
            "next_actions": [list(row) for row in self.next_actions], "done": bool(self.done),
            "episode_id": str(self.episode_id), "turn": int(self.turn),
            "action_key": str(self.action_key), "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, value: Dict[str, object]) -> "Transition":
        if str(value.get("schema", "")) != "terminal_dqn.transition.v1":
            raise ValueError("unknown transition schema")
        state = [_finite(v) for v in list(value.get("state", []))]
        action = [_finite(v) for v in list(value.get("action", []))]
        next_state = [_finite(v) for v in list(value.get("next_state", []))]
        next_actions = [[_finite(x) for x in list(row)]
                        for row in list(value.get("next_actions", []))]
        if len(state) != STATE_DIM or len(action) != ACTION_DIM or len(next_state) != STATE_DIM:
            raise ValueError("transition feature dimension mismatch")
        if any(len(row) != ACTION_DIM for row in next_actions):
            raise ValueError("next-action feature dimension mismatch")
        meta = value.get("metadata", {})
        return cls(state, action, _finite(value.get("reward", 0.0)), next_state,
                   next_actions, bool(value.get("done", False)), str(value.get("episode_id", "")),
                   int(_finite(value.get("turn", 0.0))), str(value.get("action_key", "")),
                   dict(meta) if isinstance(meta, dict) else {})


class ReplayBuffer:
    """Deterministic fixed-capacity replay; sampling is driven by a caller-owned RNG."""

    def __init__(self, capacity: int) -> None:
        self.capacity = max(1, int(capacity))
        self.items: List[Transition] = []
        self.next_index = 0

    def append(self, transition: Transition) -> None:
        if not isinstance(transition, Transition):
            raise TypeError("ReplayBuffer accepts Transition objects")
        if len(self.items) < self.capacity:
            self.items.append(transition)
        else:
            self.items[self.next_index] = transition
        self.next_index = (self.next_index + 1) % self.capacity

    def extend(self, transitions: Iterable[Transition]) -> None:
        for transition in transitions:
            self.append(transition)

    def sample(self, count: int, rng: random.Random) -> List[Transition]:
        if not self.items:
            return []
        count = max(1, min(int(count), len(self.items)))
        # sample without replacement preserves fixed-seed reproducibility and avoids duplicate
        # rows dominating a tiny deterministic smoke batch.
        return [self.items[index] for index in rng.sample(range(len(self.items)), count)]

    def save_jsonl(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as handle:
            for item in self.items:
                handle.write(json.dumps(item.as_dict(), sort_keys=True) + "\n")

    @classmethod
    def load_jsonl(cls, path: str, capacity: int) -> "ReplayBuffer":
        result = cls(capacity)
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line:
                    result.append(Transition.from_dict(json.loads(line)))
        return result


class TinyQNet:
    """A compact encoder with separate Q and replay-only auxiliary heads.

    Encoder: h = tanh(W_e s + b_e)
    Q head:  Q(s,a) = w_q . [h,a] + b_q
    WDL head and action-ranking head are auxiliary only.  No external numeric package is used
    so the same checkpoint can execute in the competition Python runtime.
    """

    def __init__(self, hidden_dim: int, seed: int) -> None:
        self.hidden_dim = max(4, min(256, int(hidden_dim)))
        rng = random.Random(int(seed))
        scale = 1.0 / math.sqrt(float(STATE_DIM))
        self.encoder = [[rng.uniform(-scale, scale) for _ in range(STATE_DIM)]
                        for _ in range(self.hidden_dim)]
        self.encoder_bias = [0.0] * self.hidden_dim
        qdim = self.hidden_dim + ACTION_DIM
        qscale = 1.0 / math.sqrt(float(qdim))
        self.q_head = [rng.uniform(-qscale, qscale) for _ in range(qdim)]
        self.q_bias = 0.0
        self.action_head = [rng.uniform(-qscale, qscale) for _ in range(qdim)]
        self.action_bias = 0.0
        self.wdl_head = [[rng.uniform(-qscale, qscale) for _ in range(self.hidden_dim)]
                         for _ in range(3)]
        self.wdl_bias = [0.0, 0.0, 0.0]

    @staticmethod
    def _state(state: Sequence[float]) -> List[float]:
        if len(state) != STATE_DIM:
            raise ValueError("state feature dimension mismatch")
        return [_clip(_finite(value), -10.0, 10.0) for value in state]

    @staticmethod
    def _action(action: Sequence[float]) -> List[float]:
        if len(action) != ACTION_DIM:
            raise ValueError("action feature dimension mismatch")
        return [_clip(_finite(value), -10.0, 10.0) for value in action]

    def encode(self, state: Sequence[float]) -> List[float]:
        src = self._state(state)
        out = []
        for row, bias in zip(self.encoder, self.encoder_bias):
            out.append(math.tanh(_clip(sum(w * x for w, x in zip(row, src)) + bias,
                                       -20.0, 20.0)))
        return out

    def q(self, state: Sequence[float], action: Sequence[float]) -> float:
        hidden = self.encode(state)
        vector = hidden + self._action(action)
        return _clip(sum(w * x for w, x in zip(self.q_head, vector)) + self.q_bias,
                     -1.0e4, 1.0e4)

    def q_many(self, state: Sequence[float], actions: Sequence[Sequence[float]]) -> List[float]:
        hidden = self.encode(state)
        result = []
        for action in actions:
            vector = hidden + self._action(action)
            result.append(_clip(sum(w * x for w, x in zip(self.q_head, vector)) + self.q_bias,
                                -1.0e4, 1.0e4))
        return result

    def _backprop_encoder(self, state: Sequence[float], hidden: Sequence[float], grad_hidden: Sequence[float],
                          learning_rate: float) -> None:
        src = self._state(state)
        for h in range(self.hidden_dim):
            grad_pre = _clip(grad_hidden[h] * (1.0 - hidden[h] * hidden[h]), -10.0, 10.0)
            for index, value in enumerate(src):
                self.encoder[h][index] = _clip(self.encoder[h][index] - learning_rate * grad_pre * value,
                                                -100.0, 100.0)
            self.encoder_bias[h] = _clip(self.encoder_bias[h] - learning_rate * grad_pre,
                                         -100.0, 100.0)

    def train_q(self, state: Sequence[float], action: Sequence[float], target: float,
                learning_rate: float) -> float:
        """One squared-TD-error step.  The Q head and encoder, not aux heads, update."""
        hidden = self.encode(state)
        act = self._action(action)
        vector = hidden + act
        prediction = _clip(sum(w * x for w, x in zip(self.q_head, vector)) + self.q_bias,
                           -1.0e4, 1.0e4)
        error = _clip(prediction - _finite(target), -100.0, 100.0)
        old_q = list(self.q_head)
        for index, value in enumerate(vector):
            self.q_head[index] = _clip(self.q_head[index] - learning_rate * error * value,
                                       -100.0, 100.0)
        self.q_bias = _clip(self.q_bias - learning_rate * error, -100.0, 100.0)
        self._backprop_encoder(state, hidden, [error * old_q[index]
                                                for index in range(self.hidden_dim)], learning_rate)
        return 0.5 * error * error

    def train_auxiliary(self, state: Sequence[float], action_set: Sequence[Sequence[float]],
                        observed_index: Optional[int], wdl: Optional[int],
                        learning_rate: float) -> Dict[str, float]:
        """Replay-only WDL and observed-action losses; the Q head is untouched."""
        hidden = self.encode(state)
        grad_hidden = [0.0] * self.hidden_dim
        metrics = {"wdl_loss": 0.0, "action_loss": 0.0}
        if wdl in (0, 1, 2):
            logits = [sum(w * x for w, x in zip(row, hidden)) + bias
                      for row, bias in zip(self.wdl_head, self.wdl_bias)]
            probs = _softmax(logits)
            metrics["wdl_loss"] = -math.log(max(EPS, probs[int(wdl)]))
            old_wdl = [list(row) for row in self.wdl_head]
            for klass in range(3):
                grad = probs[klass] - (1.0 if klass == int(wdl) else 0.0)
                for index, value in enumerate(hidden):
                    self.wdl_head[klass][index] = _clip(
                        self.wdl_head[klass][index] - learning_rate * grad * value, -100.0, 100.0)
                    grad_hidden[index] += grad * old_wdl[klass][index]
                self.wdl_bias[klass] = _clip(self.wdl_bias[klass] - learning_rate * grad, -100.0, 100.0)
        if action_set and observed_index is not None and 0 <= observed_index < len(action_set):
            clean_actions = [self._action(action) for action in action_set]
            logits = [sum(w * x for w, x in zip(self.action_head, hidden + action)) + self.action_bias
                      for action in clean_actions]
            probs = _softmax(logits)
            metrics["action_loss"] = -math.log(max(EPS, probs[int(observed_index)]))
            old_head = list(self.action_head)
            for row_index, action in enumerate(clean_actions):
                grad = probs[row_index] - (1.0 if row_index == int(observed_index) else 0.0)
                vector = hidden + action
                for index, value in enumerate(vector):
                    self.action_head[index] = _clip(
                        self.action_head[index] - learning_rate * grad * value, -100.0, 100.0)
                self.action_bias = _clip(self.action_bias - learning_rate * grad, -100.0, 100.0)
                for index in range(self.hidden_dim):
                    grad_hidden[index] += grad * old_head[index]
        self._backprop_encoder(state, hidden, grad_hidden, learning_rate)
        return metrics

    def copy(self) -> "TinyQNet":
        result = TinyQNet(self.hidden_dim, 0)
        result.encoder = [list(row) for row in self.encoder]
        result.encoder_bias = list(self.encoder_bias)
        result.q_head = list(self.q_head)
        result.q_bias = float(self.q_bias)
        result.action_head = list(self.action_head)
        result.action_bias = float(self.action_bias)
        result.wdl_head = [list(row) for row in self.wdl_head]
        result.wdl_bias = list(self.wdl_bias)
        return result

    def as_dict(self) -> Dict[str, object]:
        return {"hidden_dim": self.hidden_dim, "encoder": self.encoder,
                "encoder_bias": self.encoder_bias, "q_head": self.q_head, "q_bias": self.q_bias,
                "action_head": self.action_head, "action_bias": self.action_bias,
                "wdl_head": self.wdl_head, "wdl_bias": self.wdl_bias}

    @classmethod
    def from_dict(cls, value: Dict[str, object]) -> "TinyQNet":
        result = cls(int(value.get("hidden_dim", 0)), 0)
        try:
            result.encoder = [[_finite(x) for x in list(row)] for row in list(value["encoder"])]
            result.encoder_bias = [_finite(x) for x in list(value["encoder_bias"])]
            result.q_head = [_finite(x) for x in list(value["q_head"])]
            result.q_bias = _finite(value["q_bias"])
            result.action_head = [_finite(x) for x in list(value["action_head"])]
            result.action_bias = _finite(value["action_bias"])
            result.wdl_head = [[_finite(x) for x in list(row)] for row in list(value["wdl_head"])]
            result.wdl_bias = [_finite(x) for x in list(value["wdl_bias"])]
        except (KeyError, TypeError, ValueError) as exc:
            raise CheckpointError("checkpoint network payload is malformed") from exc
        if (len(result.encoder) != result.hidden_dim
                or any(len(row) != STATE_DIM for row in result.encoder)
                or len(result.encoder_bias) != result.hidden_dim
                or len(result.q_head) != result.hidden_dim + ACTION_DIM
                or len(result.action_head) != result.hidden_dim + ACTION_DIM
                or len(result.wdl_head) != 3
                or any(len(row) != result.hidden_dim for row in result.wdl_head)
                or len(result.wdl_bias) != 3):
            raise CheckpointError("checkpoint network dimensions differ from ABI")
        return result

    def distance(self, other: "TinyQNet") -> float:
        if self.hidden_dim != other.hidden_dim:
            return float("inf")
        values = []
        for own, peer in zip(self.encoder, other.encoder):
            values.extend(abs(a - b) for a, b in zip(own, peer))
        values.extend(abs(a - b) for a, b in zip(self.q_head, other.q_head))
        values.append(abs(self.q_bias - other.q_bias))
        return sum(values) / max(1, len(values))


class DoubleDQNPolicy:
    """Online/target networks plus checkpoint metadata used by train and deployment."""

    def __init__(self, hidden_dim: int, seed: int, config_hash: str) -> None:
        self.online = TinyQNet(hidden_dim, seed)
        self.target = self.online.copy()
        self.seed = int(seed)
        self.config_hash = str(config_hash)
        self.pretrain_steps = 0
        self.posttrain_steps = 0
        self.target_syncs = 1

    def q_values(self, state: Sequence[float], actions: Sequence[Sequence[float]]) -> List[float]:
        return self.online.q_many(state, actions)

    def choose(self, state: Sequence[float], actions: Sequence[Sequence[float]],
               epsilon: float, rng: random.Random) -> Tuple[int, float]:
        if not actions:
            raise ValueError("cannot choose from empty legal action support")
        epsilon = max(0.0, min(1.0, _finite(epsilon)))
        if epsilon > 0.0 and rng.random() < epsilon:
            index = rng.randrange(len(actions))
            return index, self.online.q(state, actions[index])
        values = self.q_values(state, actions)
        index = masked_argmax(values, [True] * len(values))
        return index, values[index]

    def checkpoint_payload(self) -> Dict[str, object]:
        return {
            "schema": CHECKPOINT_SCHEMA, "feature_schema": FEATURE_SCHEMA,
            "state_dim": STATE_DIM, "action_dim": ACTION_DIM, "config_hash": self.config_hash,
            "seed": self.seed, "pretrain_steps": self.pretrain_steps,
            "posttrain_steps": self.posttrain_steps, "target_syncs": self.target_syncs,
            "online": self.online.as_dict(), "target": self.target.as_dict(),
        }

    def save(self, path: str) -> None:
        payload = self.checkpoint_payload()
        document = {"payload": payload,
                    "sha256": hashlib.sha256(_canonical_bytes(payload)).hexdigest()}
        directory = os.path.dirname(os.path.abspath(path))
        if directory:
            os.makedirs(directory, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".terminal_dqn_", suffix=".json", dir=directory or None)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(document, handle, sort_keys=True, separators=(",", ":"))
                handle.write("\n")
            os.replace(tmp, path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    @classmethod
    def load(cls, path: str, expected_config_hash: str, require_posttrain: bool = True) -> "DoubleDQNPolicy":
        try:
            with open(path, "r", encoding="utf-8") as handle:
                document = json.load(handle)
            payload = document["payload"]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise CheckpointError("checkpoint cannot be read") from exc
        if not isinstance(payload, dict):
            raise CheckpointError("checkpoint payload is not an object")
        digest = hashlib.sha256(_canonical_bytes(payload)).hexdigest()
        if str(document.get("sha256", "")) != digest:
            raise CheckpointError("checkpoint checksum differs")
        if (payload.get("schema") != CHECKPOINT_SCHEMA or payload.get("feature_schema") != FEATURE_SCHEMA
                or payload.get("state_dim") != STATE_DIM or payload.get("action_dim") != ACTION_DIM):
            raise CheckpointError("checkpoint schema differs")
        if str(payload.get("config_hash", "")) != str(expected_config_hash):
            raise CheckpointError("checkpoint config fingerprint differs")
        result = cls(int(payload.get("online", {}).get("hidden_dim", 0)),
                     int(_finite(payload.get("seed", 0))), str(expected_config_hash))
        result.online = TinyQNet.from_dict(dict(payload.get("online", {})))
        result.target = TinyQNet.from_dict(dict(payload.get("target", {})))
        result.pretrain_steps = max(0, int(_finite(payload.get("pretrain_steps", 0))))
        result.posttrain_steps = max(0, int(_finite(payload.get("posttrain_steps", 0))))
        result.target_syncs = max(0, int(_finite(payload.get("target_syncs", 0))))
        if require_posttrain and result.posttrain_steps <= 0:
            raise CheckpointError("checkpoint has no Q-learning post-training steps")
        return result


def double_dqn_target(online: TinyQNet, target: TinyQNet, transition: Transition,
                      gamma: float) -> float:
    """Double-DQN target: r + gamma*(1-done)*Q_target(s', argmax_a Q_online(s',a))."""
    reward = _finite(transition.reward)
    if transition.done or not transition.next_actions:
        return reward
    online_values = online.q_many(transition.next_state, transition.next_actions)
    selected = masked_argmax(online_values, [True] * len(online_values))
    evaluation = target.q(transition.next_state, transition.next_actions[selected])
    return _clip(reward + max(0.0, min(1.0, _finite(gamma, 0.99))) * evaluation,
                 -1.0e4, 1.0e4)


class DoubleDQNTrainer:
    """Actual off-policy Double-DQN optimizer with periodic target-network copies."""

    def __init__(self, policy: DoubleDQNPolicy, gamma: float, learning_rate: float,
                 target_update: int) -> None:
        self.policy = policy
        self.gamma = max(0.0, min(1.0, _finite(gamma, 0.99)))
        self.learning_rate = max(1.0e-8, min(1.0, _finite(learning_rate, 0.001)))
        self.target_update = max(1, int(target_update))

    def update(self, batch: Sequence[Transition]) -> Dict[str, float]:
        if not batch:
            return {"loss": 0.0, "bellman_residual": 0.0, "target_lag": self.policy.online.distance(self.policy.target),
                    "updates": 0.0, "target_synced": 0.0}
        losses = []
        residuals = []
        synced = 0.0
        for transition in batch:
            target = double_dqn_target(self.policy.online, self.policy.target, transition, self.gamma)
            prediction = self.policy.online.q(transition.state, transition.action)
            residuals.append(abs(target - prediction))
            losses.append(self.policy.online.train_q(transition.state, transition.action, target,
                                                     self.learning_rate))
            self.policy.posttrain_steps += 1
            if self.policy.posttrain_steps % self.target_update == 0:
                self.policy.target = self.policy.online.copy()
                self.policy.target_syncs += 1
                synced = 1.0
        return {"loss": sum(losses) / len(losses),
                "bellman_residual": sum(residuals) / len(residuals),
                "target_lag": self.policy.online.distance(self.policy.target),
                "updates": float(len(batch)), "target_synced": synced}


def wdl_class(value: object) -> Optional[int]:
    """Map replay outcome -1/0/+1 to loss/draw/win classes without treating it as Q."""
    outcome = _finite(value, 99.0)
    if outcome < -0.5:
        return 0
    if outcome > 0.5:
        return 2
    if -0.5 <= outcome <= 0.5:
        return 1
    return None


def action_coverage(transitions: Sequence[Transition]) -> Dict[str, object]:
    keys = sorted({item.action_key for item in transitions if item.action_key})
    by_turn: Dict[str, int] = {}
    for item in transitions:
        key = str(item.turn)
        by_turn[key] = by_turn.get(key, 0) + 1
    return {"distinct_actions": len(keys), "transitions": len(transitions),
            "coverage": (float(len(keys)) / max(1, len(transitions))), "by_turn": by_turn}
