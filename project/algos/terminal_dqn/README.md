# terminal_dqn: finite legal-action Double DQN

This is a research-only value-based RL branch. It is not a full-game GTO solver, CFR variant, MCTS implementation, policy-gradient method, or a replay-imitation policy.

At each public Terminal deploy state, the actor observes its own/enemy HP and SP/MP, all stationary structures and pending removals, turn number, recent observed breach locations, and the supplied config. Coordinates are actor-canonical: the acting player is represented as bottom-side player 1. No hidden opponent action is used.

The legal action abstraction is finite and state-dependent. The copied candidate compiler produces ordered stationary build/upgrade/remove operations plus mobile deploys; `resolve_my_plan` greedily replays them against occupancy, territory, costs, resources, and `max_mobiles_per_player`, all from config. Duplicate resolved operation signatures collapse, and `dqn.max_legal_actions` bounds the support to 1–48 plans. A legal action is the resulting full resolved plan, not its candidate index.

`s` has 37 actor-canonical features: turn, health/resources, base/upgraded structure counts and health by side/type, flank density, breach history, and six config-derived combat/economy features. `a` has 12 resolved-plan features: build/upgrade/remove/deploy counts, SP/MP spent, final structure count, and mobile count. The action index never enters the model.

The network is dependency-free: `h=tanh(W_e s+b_e)` and `Q(s,a)=w_q·[h,a]+b_q`. Deployment compiles legal actions, evaluates every `Q(s,a)`, and applies the first deterministic `argmax` over that legal set. A static legal fallback is used only if startup/checkpoint load, malformed runtime state, or deadline control flow fails; it is never an alternative Q-policy route. Runtime requires a checksum-valid checkpoint with the same config fingerprint and `posttrain_steps > 0`.

Posttraining uses seeded epsilon-greedy self-play only for data collection. It resolves both complete legal plans with the copied Rust/bundled/Python exact action-phase bridge, then applies config-derived next-deploy income and structure generation. Rewards are net HP damage divided by the configured starting HP, plus terminal win/loss reward, and are clipped by the DQN control. The Double-DQN target is:

`y = r` for terminal transitions; otherwise `y = r + gamma * Q_target(s', argmax_{a' legal} Q_online(s',a'))`.

The online network is optimized against squared TD error; the target network is copied every configured `target_update` Q steps. Replay WDL and observed replay actions are used only by `pretrain.py` to update the shared encoder plus WDL and observed-action ranking heads. They never write the Q head or become Bellman targets.

Limitations: the support is a bounded candidate abstraction rather than all legal Terminal plans; candidate geometry is inherited, not learned. The copied action-phase simulator is exact for a committed joint deploy/action phase. Equal-HP turn-cap self-play games are labeled draws because the engine's cumulative-runtime tiebreak is not a policy-state signal in offline self-play. No strength claim is made until the parent runs held-out diagnostics and engine matches.
