from __future__ import annotations

import pytest

from algos.res_cfr.core.game import PlayerState, PublicState


@pytest.fixture
def special_config():
    def stationary(name, cost, hp, **extra):
        return {
            "shorthand": name, "unitCategory": 0, "cost1": cost,
            "startHealth": hp, "refundPercentage": 0.75,
            "turnsRequiredToRemove": 1,
            "upgrade": {"cost1": cost, "startHealth": hp * 2, **extra},
            **extra,
        }

    def mobile(name, cost, hp, speed, damage):
        return {
            "shorthand": name, "unitCategory": 1, "cost2": cost,
            "startHealth": hp, "speed": speed,
            "attackDamageWalker": damage, "attackDamageTower": damage,
            "attackRange": 3.5, "playerBreachDamage": 1,
            "metalForBreach": 1,
        }

    return {
        "_official": True,
        "unitInformation": [
            stationary("FF", 1, 40),
            stationary("EF", 4, 30, shieldRange=3.5, shieldPerUnit=3),
            stationary("DF", 2, 75, attackRange=4.5, attackDamageWalker=5),
            mobile("PI", 1, 15, 1.0, 2),
            mobile("EI", 3, 40, 0.5, 8),
            mobile("SI", 1, 40, 1.0, 4),
        ],
        "resources": {
            "startingHP": 30, "startingCores": 40, "startingBits": 5,
            "coresPerRound": 5, "bitsPerRound": 5, "maxBits": 40,
            "bitDecayPerRound": 0.25, "bitGrowthRate": 1,
            "turnIntervalForBitSchedule": 10,
            "economyRestoreRule": "legacy",
        },
    }


@pytest.fixture
def public_state():
    return PublicState(
        turn=8,
        p1=PlayerState(30, 40, 16),
        p2=PlayerState(30, 40, 16),
        structures=(),
        history=(),
        history_limit=12,
        next_uid=1,
        identity_complete=True,
    )
