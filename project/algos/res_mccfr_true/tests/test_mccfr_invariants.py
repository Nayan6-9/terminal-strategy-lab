from __future__ import annotations

import pytest

from algos.res_mccfr_true.mccfr import ExternalSamplingMCCFR, sampling_correction
from algos.res_mccfr_true.types import DeadlineExceeded, SolveLimits, Transition, stable_digest


class MatrixGame:
    def __init__(self, *, reverse=False, payoffs=None):
        order = ("B", "A") if reverse else ("A", "B")
        columns = ("R", "L") if reverse else ("L", "R")
        self.rows, self.columns = order, columns
        self.payoffs = payoffs or {
            ("A", "L"): 1.0, ("A", "R"): -1.0,
            ("B", "L"): -1.0, ("B", "R"): 1.0,
        }

    def begin(self):
        return "root"

    def is_terminal(self, node):
        return False

    def actions(self, node, player):
        assert node == "root"
        return self.rows if player == 1 else self.columns

    def public_key(self, node):
        return {"node": node}

    def support_version(self, node, player):
        del node
        return tuple(sorted(self.rows if player == 1 else self.columns))

    def step_joint(self, node, row, column):
        assert node == "root"
        return Transition(utility=self.payoffs[(row, column)])


def test_average_strategy_and_seeded_determinism():
    first = ExternalSamplingMCCFR(MatrixGame(), seed=771).run(3000)
    second = ExternalSamplingMCCFR(MatrixGame(), seed=771).run(3000)
    assert first.complete and second.complete
    assert first.average_strategy == second.average_strategy
    assert first.current_strategy == second.current_strategy
    assert first.root_p1_strategy == second.root_p1_strategy
    assert first.root_p2_strategy == second.root_p2_strategy
    assert first.simulator_calls == 4  # transition cache, never a payoff matrix build
    assert tuple(first.root_p1_strategy.values()) == pytest.approx((0.5, 0.5), abs=0.08)
    assert tuple(first.root_p2_strategy.values()) == pytest.approx((0.5, 0.5), abs=0.08)


def test_action_permutation_does_not_change_seeded_result():
    normal = ExternalSamplingMCCFR(MatrixGame(reverse=False), seed=41).run(500)
    permuted = ExternalSamplingMCCFR(MatrixGame(reverse=True), seed=41).run(500)
    assert normal.average_strategy == permuted.average_strategy
    assert normal.current_strategy == permuted.current_strategy
    assert normal.root_p1_strategy == permuted.root_p1_strategy
    assert normal.root_p2_strategy == permuted.root_p2_strategy


def test_zero_mass_infoset_is_not_published_as_uniform_average():
    solver = ExternalSamplingMCCFR(MatrixGame(), seed=17)
    solver.iterate(traverser=1)
    result = solver.run(1)
    p1_key = next(key for key in solver.tables if key.player == 1)
    p2_key = next(key for key in solver.tables if key.player == 2)

    assert p1_key not in result.average_strategy
    assert result.average_weights[p1_key] == 0.0
    assert result.average_visits[p1_key] == 0
    assert p2_key in result.average_strategy
    assert result.average_weights[p2_key] == pytest.approx(1.0)
    assert result.average_visits[p2_key] == 1


class ChanceToy:
    """A has payoff 4 with p=.25 else 0; B always pays 1 (equal expectation)."""

    def begin(self):
        return "chance"

    def is_terminal(self, node):
        return False

    def is_chance(self, node):
        return node == "chance"

    def chance_outcomes(self, node):
        assert node == "chance"
        return (("hit", 0.25), ("miss", 0.75))

    def step_chance(self, node, action):
        assert node == "chance"
        return Transition(next_node="decision:" + action)

    def actions(self, node, player):
        assert node.startswith("decision:")
        return ("A", "B") if player == 1 else ("only",)

    def public_key(self, node):
        # Chance outcome is observed by the mechanics but deliberately shares
        # this toy infoset to make the regret sampling expectation nontrivial.
        assert node.startswith("decision:")
        return "shared-decision"

    def support_version(self, node, player):
        del node
        return ("A", "B") if player == 1 else ("only",)

    def step_joint(self, node, row, column):
        assert column == "only"
        hit = node.endswith("hit")
        return Transition(utility=(4.0 if hit else 0.0) if row == "A" else 1.0)


def test_chance_sampled_regret_is_unbiased_on_equal_value_toy():
    estimates = []
    action_a = stable_digest("A")
    for seed in range(800):
        solver = ExternalSamplingMCCFR(ChanceToy(), seed=seed)
        solver.iterate(traverser=1)
        p1_table = next(table for key, table in solver.tables.items() if key.player == 1)
        estimates.append(p1_table.regrets[action_a])
    assert sum(estimates) / len(estimates) == pytest.approx(0.0, abs=0.09)
    assert set(estimates) == {-0.5, 1.5}


def test_reach_weight_sampling_correction_and_trace():
    assert sampling_correction(0.12, 0.06) == pytest.approx(2.0)
    with pytest.raises(Exception):
        sampling_correction(1.0, 0.0)
    solver = ExternalSamplingMCCFR(ChanceToy(), seed=9)
    solver.iterate(traverser=1)
    average_events = [event for event in solver.last_trace if event["event"] == "average"]
    assert average_events
    for event in average_events:
        assert event["correction"] * event["sampling_reach"] == pytest.approx(event["own_reach"])


class StopAfterOneCell(MatrixGame):
    def __init__(self, flag):
        super().__init__()
        self.flag = flag

    def step_joint(self, node, row, column):
        result = super().step_joint(node, row, column)
        self.flag["stop"] = True
        return result


def test_interrupted_iteration_is_atomic():
    flag = {"stop": False}
    limits = SolveLimits(should_stop=lambda: flag["stop"], seed=1)
    solver = ExternalSamplingMCCFR(StopAfterOneCell(flag), limits=limits)
    with pytest.raises(DeadlineExceeded):
        solver.iterate(traverser=1)
    assert solver.iterations == 0
    assert solver.simulator_calls == 1
    assert all(all(value == 0.0 for value in table.regrets.values()) for table in solver.tables.values())
    assert all(all(value == 0.0 for value in table.strategy_sum.values()) for table in solver.tables.values())
    assert all(table.average_weight == 0.0 and table.average_visits == 0 for table in solver.tables.values())
