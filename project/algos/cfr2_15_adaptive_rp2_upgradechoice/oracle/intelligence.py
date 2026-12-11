"""Online opponent fingerprinting and repetition-weighted response attention.

The tracker consumes only public board states and action-frame spawn events.  It
keeps a compact, deterministic motif posterior that can later be replaced by a
neural predictor without coupling inference to the legal response toolkit.
"""
from __future__ import annotations

from collections import Counter, defaultdict

from .adapter import DF, EF, FF, PI, EI, SI
from .safety import finite_number


_MOBILE_NAME = {PI: "scout", EI: "demolisher", SI: "interceptor"}


def _local_xy(x, y):
    """Opponent absolute coordinate to its bottom-relative local frame."""
    return 27 - int(x), 27 - int(y)


def _lane(x):
    x = int(x)
    if x <= 9:
        return "left"
    if x >= 18:
        return "right"
    return "center"


class OpponentIntelligence:
    """Bounded within-game motif counts plus an NN-ready public feature vector."""

    def __init__(self, params):
        self.params = dict(params or {})
        self.motifs = Counter()
        self._previous = None
        self._previous_sp = None
        self._wave_events = defaultdict(dict)
        self._finalized_wave_turns = set()
        self.observed_turns = 0

    @staticmethod
    def _structure_snapshot(board):
        return {(int(s.x), int(s.y), int(s.t)): bool(s.up) for s in board.opp_structs}

    def _finalize_waves(self, before_turn):
        for turn in sorted(self._wave_events):
            if turn >= before_turn or turn in self._finalized_wave_turns:
                continue
            events = list(self._wave_events[turn].values())
            self._finalized_wave_turns.add(turn)
            if not events:
                continue
            by_type = Counter(event[0] for event in events)
            kind, count = max(by_type.items(), key=lambda item: (item[1], -item[0]))
            name = _MOBILE_NAME.get(kind)
            if name is None:
                continue
            self.motifs[f"mobile_{name}"] += 1
            dominant = [event for event in events if event[0] == kind]
            lane = Counter(event[1] for event in dominant).most_common(1)[0][0]
            self.motifs[f"mobile_{name}_{lane}"] += 1
            if count >= max(1, int(self.params.get("dense_wave_min", 8))):
                self.motifs[f"mobile_{name}_dense"] += 1

    def update_board(self, board):
        """Observe one deploy state exactly once and update stationary motifs."""
        self._finalize_waves(int(board.turn))
        current = self._structure_snapshot(board)
        if self._previous is not None:
            new = [key for key in current if key not in self._previous]
            upgraded = [key for key, is_up in current.items()
                        if is_up and key in self._previous and not self._previous[key]]
            removed = [key for key in self._previous if key not in current]
            types = Counter(key[2] for key in new)
            total_new = len(new)
            if total_new == 0 and not upgraded and not removed:
                previous_sp = finite_number(self._previous_sp, 0.0, lower=0.0)
                if finite_number(board.opp_sp, 0.0, lower=0.0) >= previous_sp:
                    self.motifs["stationary_bank"] += 1
            if types[DF] >= max(2, (total_new + 1) // 2):
                self.motifs["stationary_turret"] += 1
            if types[FF] >= max(2, (total_new + 1) // 2):
                self.motifs["stationary_wall"] += 1
            if types[EF] >= max(1, (total_new + 2) // 3):
                self.motifs["stationary_support"] += 1
            if len(upgraded) >= max(1, int(self.params.get("upgrade_motif_min", 2))):
                self.motifs["stationary_upgrade"] += 1
            if removed:
                self.motifs["stationary_rotate"] += 1
            for key in new:
                local_x, _local_y = _local_xy(key[0], key[1])
                self.motifs[f"stationary_{_lane(local_x)}"] += 1

        local_turrets = [_local_xy(s.x, s.y) for s in board.opp_structs if s.t == DF]
        carpet_min = max(1, int(self.params.get("carpet_turret_min", 12)))
        if len(local_turrets) >= carpet_min:
            front = sum(1 for _x, y in local_turrets if y >= 11)
            if front >= int(len(local_turrets) * finite_number(
                    self.params.get("carpet_front_fraction", 0.65), 0.65,
                    lower=0.0, upper=1.0)):
                self.motifs["stationary_carpet"] += 1

        self._previous = current
        self._previous_sp = finite_number(board.opp_sp, 0.0, lower=0.0)
        self.observed_turns += 1

    def observe_action_frame(self, state):
        info = state.get("turnInfo", []) if isinstance(state, dict) else []
        if len(info) < 2:
            return
        try:
            turn = int(info[1])
        except (TypeError, ValueError):
            return
        events = state.get("events", {})
        for event in events.get("spawn", []) if isinstance(events, dict) else []:
            if not isinstance(event, list) or len(event) < 4:
                continue
            try:
                xy, kind, uid, player = event[:4]
                kind, player = int(kind), int(player)
                local_x, _local_y = _local_xy(xy[0], xy[1])
            except (TypeError, ValueError, IndexError):
                continue
            if player != 2 or kind not in _MOBILE_NAME:
                continue
            self._wave_events[turn][str(uid)] = (kind, _lane(local_x))

    def count(self, motif):
        return int(self.motifs.get(str(motif), 0))

    def identified(self):
        threshold = max(1, int(self.params.get("identified_repeats", 3)))
        return max(self.motifs.values() or [0]) >= threshold

    def attention(self, motif):
        """Multiplicative belief attention for a response-column motif."""
        repeats = self.count(motif)
        gain = finite_number(self.params.get("repeat_attention_gain", 0.55), 0.55,
                             lower=0.0, upper=10.0)
        cap = max(0, int(self.params.get("repeat_attention_cap", 4)))
        return 1.0 + gain * min(repeats, cap)

    def security_tau(self, turn):
        """Higher security while the opponent is unidentified; exploit after repetition."""
        if self.identified():
            value = self.params.get("identified_security_tau", 0.0)
        elif int(turn) < max(0, int(self.params.get("thin_evidence_turns", 5))):
            value = self.params.get("thin_evidence_security_tau", 0.0)
        else:
            value = self.params.get("base_security_tau", 0.0)
        return finite_number(value, 0.0, lower=0.0, upper=1.0)

    def feature_vector(self, board):
        """Fixed public features for a future small NN opponent encoder."""
        counts = Counter(s.t for s in board.opp_structs)
        upgraded = sum(bool(s.up) for s in board.opp_structs)
        scale = max(1.0, finite_number(self.params.get("feature_count_scale", 32.0), 32.0,
                                       lower=1.0))
        repeat_scale = max(1.0, finite_number(
            self.params.get("feature_repeat_scale", 4.0), 4.0, lower=1.0))
        keys = ("stationary_carpet", "stationary_wall", "stationary_upgrade",
                "stationary_bank", "mobile_scout", "mobile_demolisher")
        return tuple([
            min(1.0, counts[FF] / scale), min(1.0, counts[EF] / scale),
            min(1.0, counts[DF] / scale), min(1.0, upgraded / scale),
            min(1.0, finite_number(board.opp_sp, 0.0, lower=0.0) / scale),
            min(1.0, finite_number(board.opp_mp, 0.0, lower=0.0) / scale),
        ] + [min(1.0, self.count(key) / repeat_scale) for key in keys])
