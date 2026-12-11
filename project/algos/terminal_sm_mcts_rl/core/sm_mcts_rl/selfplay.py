"""Whole-game exact self-play records for policy/value supervision."""
from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .learning import RECORD_VERSION, TrainingExample, observable_features
from .mcts import SearchConfig, SearchResult, SimultaneousMCTS, action_key, public_state_key


@dataclass
class SelfPlayGame:
    game_id: str
    records: Tuple[Mapping[str, Any], ...]
    return_p1: float
    return_kind: str
    turns: int


class SelfPlayRunner:
    """Generate search-visit policy targets and resolved/truncated value labels.

    The runner does not reuse a previous game's tree.  Within a game the MCTS
    transposition table is reused only by its exact public-state/context keys.
    """

    def __init__(self, model: Any, search: Optional[SimultaneousMCTS] = None,
                 depth: int = 3, simulations: int = 96) -> None:
        self.model = model
        self.search = search or SimultaneousMCTS(model)
        self.depth = max(1, int(depth))
        self.simulations = max(1, int(simulations))

    @staticmethod
    def _public_wire(state: Any) -> Any:
        method = getattr(state, "canonical_bytes", None)
        if callable(method):
            try:
                return json.loads(method().decode("utf-8"))
            except (AttributeError, TypeError, UnicodeDecodeError, ValueError, json.JSONDecodeError):
                pass
        return {"state_key": public_state_key(state)}

    def play(self, initial_state: Any, game_id: str, seed: int, max_turns: int = 100) -> SelfPlayGame:
        self.search.clear()
        state = initial_state
        staged: List[Dict[str, Any]] = []
        terminal_value: Optional[float] = None
        return_kind = "truncated"
        for ply in range(max(1, int(max_turns))):
            result = self.search.search(
                state,
                SearchConfig(max_depth=self.depth, max_simulations=self.simulations, seed=int(seed) + ply),
            )
            if result.fallback:
                break
            actions_p1 = tuple(self.model.legal_actions(state, 1))
            actions_p2 = tuple(self.model.legal_actions(state, 2))
            common = {
                "schema": RECORD_VERSION,
                "game_id": str(game_id),
                "seed": int(seed),
                "turn": int(getattr(state, "turn", ply)),
                "public_state": self._public_wire(state),
                "state_key": public_state_key(state),
                "tree_context": str(self.model.tree_context_key()),
                "depth_limit": self.depth,
                "simulations": result.simulations,
                "search_depth_reached": result.max_depth_reached,
                "selected_p1": action_key(result.p1_action, 1),
                "selected_p2": action_key(result.p2_action, 2),
            }
            for actor, actions, distribution in ((1, actions_p1, result.p1_policy), (2, actions_p2, result.p2_policy)):
                staged.append(dict(common, actor=actor,
                                   features=list(observable_features(state, actor, 64)),
                                   legal_actions=[action_key(action, actor) for action in actions],
                                   visit_target=dict(distribution)))
            outcome = self.model.step_joint(state, result.p1_action, result.p2_action)
            if not outcome.complete:
                break
            if outcome.terminal_value_p1 is not None:
                terminal_value = float(outcome.terminal_value_p1)
                return_kind = "resolved"
                break
            if outcome.next_state is None:
                break
            state = outcome.next_state
        if terminal_value is None:
            terminal_value = float(self.model.leaf_value(state))
        labelled = []
        for record in staged:
            actor = int(record["actor"])
            record = dict(record)
            record["return_kind"] = return_kind
            record["value_target"] = terminal_value if actor == 1 else -terminal_value
            # Validate the complete support/visit target before it becomes a
            # trainable row.  This is why ordinary replay imitation cannot
            # enter this data path.
            TrainingExample.from_record(record)
            labelled.append(record)
        return SelfPlayGame(str(game_id), tuple(labelled), terminal_value, return_kind, len(staged) // 2)

    @staticmethod
    def append_jsonl(path: str, game: SelfPlayGame) -> None:
        with open(path, "a") as stream:
            for record in game.records:
                stream.write(json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")
