//! PUCT search over the sequential-placement action space.
//!
//! Tree nodes are *partial turns*: the board state is fixed at the root
//! (Terminal's build phase does not resolve anything until both players
//! submit), so each node only carries the accumulated pending deployment.
//! Visiting an END_TURN edge samples an opponent deployment from the policy
//! net (or a no-op without weights), simulates the full action phase with
//! the engine crate, and backs up the value-net evaluation of the resulting
//! next-turn state (+1/-1 on game end). Because the opponent is re-sampled
//! on every END_TURN visit, edge values average over the opponent model --
//! a practical answer to Terminal being a simultaneous-move game.

use crate::actions::{legal_mask, Action, PendingTurn};
use crate::candidates;
use crate::eval::static_eval;
use crate::features::{encode, FEATURE_CHANNELS};
use engine::config::Config;
use engine::sim::Simulator;
use engine::state::{BuildAction, Deployment, GameState};
use nn::model::{Network, END_TURN_INDEX, POLICY_SIZE};
use nn::ops::masked_softmax;
use std::time::Instant;

pub struct SearchParams {
    pub c_puct: f32,
    /// Hard cap on atomic actions per turn (tree depth).
    pub max_actions: usize,
    /// Cap on opponent policy-sampled actions.
    pub max_opponent_actions: usize,
    /// Root Dirichlet-like noise fraction (self-play only).
    pub root_noise: f32,
    /// Candidate-search lookahead depth (in our turns). 1 = flat one-ply
    /// bandit (current default). >1 recursively searches our best response
    /// this many turns ahead, sampling the opponent from the policy at each
    /// turn -- an experiment in whether multi-turn lookahead helps enough to
    /// justify its cost on CPU. Each nested turn runs `inner_visits` bandit
    /// iterations, so a root visit costs ~inner_visits^(depth-1) turn sims.
    pub max_depth: usize,
    /// Bandit iterations per nested (non-root) turn when max_depth > 1.
    pub inner_visits: u32,
    /// Whether the candidate prior may use the learned Q-head (when the
    /// weights carry one). Set false for the no-Q A/B arm.
    pub use_q: bool,
    /// Total turns in a banking candidate's rollout: hold/build for the first
    /// (n-1) turns, then all-in the accumulated MP on turn n. 2 = the default
    /// "bank one turn, wave the next". Higher lets the search value saving MP
    /// across several turns for a bigger wave (more sim cost per banking
    /// visit). Clamped to >= 2.
    pub bank_wave_turns: u32,
    pub seed: u64,
}

impl Default for SearchParams {
    fn default() -> SearchParams {
        SearchParams {
            c_puct: 1.5,
            max_actions: 48,
            max_opponent_actions: 40,
            root_noise: 0.0,
            max_depth: 1,
            inner_visits: 12,
            use_q: true,
            bank_wave_turns: 2,
            seed: 0x9E3779B97F4A7C15,
        }
    }
}

pub struct SearchResult {
    pub deployment: Deployment,
    pub simulations: u32,
    pub root_value: f32,
    /// (action index, visit count) at the root, for training targets.
    pub root_visits: Vec<(usize, u32)>,
    /// Visited whole-turn candidates and their mean backed-up value, for
    /// training the candidate-value (Q) head. Empty for the atomic search.
    pub candidates: Vec<(Deployment, f32)>,
}

/// Above this amount, a pure pass is not a harmless one-turn setup.  The
/// candidate menu contains 10/14-unit tempo waves, so continuing to award
/// pass the special "bank, then best all-in" value would let it perpetually
/// postpone an attack that is already affordable.
const MAX_PURE_BANK_MP: f32 = 12.0;

/// Absolute backstop for the same failure mode.  At fourteen MP, another
/// turn of banking has already displaced a useful 10--14 scout tempo wave.
/// The opponent's bank must not disable this: doing so allowed two passive
/// policies to deadlock indefinitely while both MP totals kept growing.
const FORCE_TEMPO_MP: f32 = 14.0;

/// Full Q-head inference is much more expensive than a policy lookup.  Score
/// only the strongest policy-ranked candidates and leave the rest available
/// through the uniform PUCT floor.  This prevents a richer strategic menu
/// from consuming an entire live turn before a single simulated action phase
/// has run.
const Q_PRIOR_TOP_K: usize = 8;

struct Node {
    pending: PendingTurn,
    actions: Vec<u32>,
    priors: Vec<f32>,
    children: Vec<i32>,
    n: Vec<u32>,
    w: Vec<f32>,
}

/// PUCT arm selection over a candidate bandit: argmax of Q + c*prior*sqrt(N)
/// / (1+n_i). Shared by the root search and the recursive inner search.
fn puct_select(priors: &[f32], visits: &[u32], wsum: &[f32], total: u32, c_puct: f32) -> usize {
    let sqrt_total = ((total + 1) as f32).sqrt();
    let mut best = 0usize;
    let mut best_score = f32::NEG_INFINITY;
    for i in 0..priors.len() {
        let q = if visits[i] > 0 {
            wsum[i] / visits[i] as f32
        } else {
            0.0
        };
        let u = c_puct * priors[i] * sqrt_total / (1.0 + visits[i] as f32);
        let score = q + u;
        if score > best_score {
            best_score = score;
            best = i;
        }
    }
    best
}

/// Normalizes a weight vector to sum 1 (no-op if the sum is ~0).
fn normalize(v: &mut [f32]) {
    let s: f32 = v.iter().sum();
    if s > 1e-12 {
        for x in v.iter_mut() {
            *x /= s;
        }
    }
}

/// Interceptors are a defensive screen, not an attack.  The tempo guard is
/// specifically about converting an excessive MP bank into pressure, so a
/// deployment only satisfies it when it contains scouts or demolishers.
fn has_offense(deployment: &Deployment) -> bool {
    deployment.spawns.iter().any(|(kind, _, _)| {
        *kind == engine::config::SCOUT || *kind == engine::config::DEMOLISHER
    })
}

/// Supports are an offensive investment: placing or upgrading one without a
/// mobile wave advertises the future lane and gives the opponent a free turn
/// to remove the corridor. Delay that SP spend until it can shield units in
/// the same action phase. Existing supports remain on the board.
fn strip_unpaired_support_investment(deployment: &mut Deployment, state: &GameState) {
    if has_offense(deployment) {
        return;
    }
    deployment.builds.retain(|action| match *action {
        BuildAction::Place { kind, .. } => kind != engine::config::SUPPORT,
        BuildAction::Upgrade { x, y } => state.board[engine::geometry::idx(x, y)]
            .map(|s| s.kind != engine::config::SUPPORT)
            .unwrap_or(true),
        BuildAction::Remove { .. } => true,
    });
}

/// With live-rule walls costing one SP and turrets costing two, keeping more
/// than a small reserve is dead board value.  This is intentionally close to
/// the 8-SP reserve used by static evaluation, not the old 20-SP wartime
/// stockpile.
const FORCE_REINFORCE_SP: f32 = 12.0;

/// xorshift64* -- deterministic, dependency-free RNG.
pub struct Rng(u64);

impl Rng {
    pub fn new(seed: u64) -> Rng {
        Rng(seed.max(1))
    }
    pub fn next_u64(&mut self) -> u64 {
        let mut x = self.0;
        x ^= x >> 12;
        x ^= x << 25;
        x ^= x >> 27;
        self.0 = x;
        x.wrapping_mul(0x2545F4914F6CDD1D)
    }
    pub fn next_f32(&mut self) -> f32 {
        (self.next_u64() >> 40) as f32 / (1u64 << 24) as f32
    }
}

/// How the search imagines the opponent's reply when evaluating a candidate.
/// During the scripted training curriculum we set this to the *actual*
/// sparring partner so the search best-responds (anticipates the real
/// attack) instead of imagining a copy of its own -- possibly passive --
/// policy. Deployment-faithful evaluation and the shipped bot use `Mixed`.
#[derive(Clone, Copy, PartialEq, Eq)]
pub enum OppModel {
    /// Sample the opponent from the policy net (heuristic rush without a net).
    NetSample,
    /// Imagine an all-in rusher.
    Rush,
    /// Imagine the scripted starter (defense + reactive attack).
    Starter,
    /// Imagine a competent bot that builds the mined funnel defense AND sends
    /// massed waves -- forces our offense to crack a real base and our
    /// defense to hold. The strongest single sparring partner.
    Meta,
    /// Imagine a *distribution* of opponents -- each simulation samples a
    /// plausible foe (mostly the competent Meta bot, some rush/starter,
    /// occasionally a net-self). Robust for an unknown-opponent contest: the
    /// search values moves that hold up across opponent types, not one.
    Mixed,
}

pub struct Mcts<'a> {
    pub config: &'a Config,
    pub sim: Simulator<'a>,
    pub net: Option<&'a Network>,
    pub params: SearchParams,
    /// Opponent model used inside candidate evaluation.
    pub opp_model: OppModel,
    /// Decaying map of lanes where *this* player was breached.  The live bot
    /// fills this from action frames; self-play has the engine EventLog.
    breach_heat: Vec<f32>,
    breach_player: Option<usize>,
    rng: Rng,
}

impl<'a> Mcts<'a> {
    pub fn new(config: &'a Config, net: Option<&'a Network>, params: SearchParams) -> Mcts<'a> {
        let seed = params.seed;
        Mcts {
            config,
            sim: Simulator::new(config),
            net,
            params,
            opp_model: OppModel::Mixed,
            breach_heat: vec![0.0; engine::geometry::BOARD_CELLS],
            breach_player: None,
            rng: Rng::new(seed),
        }
    }

    /// Sets the opponent model the search assumes (builder style).
    pub fn with_opponent(mut self, model: OppModel) -> Mcts<'a> {
        self.opp_model = model;
        self
    }

    /// Supplies recent own-breach evidence in real board coordinates.
    pub fn with_breach_heat(mut self, player: usize, heat: &[f32]) -> Mcts<'a> {
        self.breach_heat.clear();
        self.breach_heat.extend_from_slice(heat);
        self.breach_heat.resize(engine::geometry::BOARD_CELLS, 0.0);
        self.breach_player = Some(player);
        self
    }

    /// Runs search until `deadline` and returns the best deployment for
    /// `player` from `state` (a decision-point state).
    pub fn search(&mut self, state: &GameState, player: usize, deadline: Instant) -> SearchResult {
        let mut nodes: Vec<Node> = Vec::with_capacity(512);
        let (root, _) = self.make_node(state, PendingTurn::new(state, player), 0, true);
        nodes.push(root);

        let mut sims = 0u32;
        let mut root_w = 0.0f32;
        while Instant::now() < deadline {
            let value = self.run_simulation(state, &mut nodes, 0, 0);
            root_w += value;
            sims += 1;
            if nodes.len() > 20_000 {
                break; // memory guard
            }
        }

        // Extract the most-visited path.
        let root_visits: Vec<(usize, u32)> = nodes[0]
            .actions
            .iter()
            .zip(nodes[0].n.iter())
            .filter(|(_, &n)| n > 0)
            .map(|(&a, &n)| (a as usize, n))
            .collect();

        let deployment;
        let mut cur = 0usize;
        loop {
            let node = &nodes[cur];
            let best = node
                .n
                .iter()
                .enumerate()
                .max_by_key(|(_, &n)| n)
                .map(|(i, &n)| (i, n));
            match best {
                Some((edge, n)) if n > 0 => {
                    if node.actions[edge] as usize == END_TURN_INDEX {
                        deployment = node.pending.to_deployment();
                        break;
                    }
                    let child = node.children[edge];
                    if child < 0 {
                        deployment = node.pending.to_deployment();
                        break;
                    }
                    cur = child as usize;
                }
                _ => {
                    deployment = nodes[cur].pending.to_deployment();
                    break;
                }
            }
        }

        SearchResult {
            deployment,
            simulations: sims,
            root_value: if sims > 0 { root_w / sims as f32 } else { 0.0 },
            root_visits,
            candidates: Vec::new(),
        }
    }

    /// Flat PUCT search over whole-turn *candidate deployments* instead of
    /// the atomic-placement tree. See candidates.rs for the rationale: with
    /// only a handful to a few-hundred simulations affordable per move on
    /// CPU, the budget must be spent comparing real strategies, not 1500
    /// near-duplicate atomic placements.
    ///
    /// Each simulation picks a candidate by PUCT, simulates the full turn
    /// against a freshly-sampled opponent reply (so a candidate's value
    /// averages over the opponent model), and backs up the blended
    /// net+static evaluation. Returns the most-visited candidate.
    pub fn search_candidates(
        &mut self,
        state: &GameState,
        player: usize,
        deadline: Instant,
    ) -> SearchResult {
        // 1. Candidate set: strategic templates + policy-net samples + a
        // bank/pass option, deduplicated.
        let (cands, banking) = self.generate_candidate_set(state, player);
        let n = cands.len();

        // 2. Priors: policy-net score per candidate, mixed with uniform so
        // every template keeps enough mass for PUCT to try it even when the
        // (possibly stall-biased) policy would never propose it.
        let mut priors = self.candidate_priors(state, player, &cands);
        if self.params.root_noise > 0.0 {
            let eps = self.params.root_noise;
            for p in priors.iter_mut() {
                *p = (1.0 - eps) * *p + eps * self.rng.next_f32();
            }
            normalize(&mut priors);
        }

        // 3. PUCT bandit until the deadline. Each visit evaluates a candidate
        // to `max_depth` turns of lookahead (depth 1 = one-turn sim + leaf).
        let depth = self.params.max_depth.max(1);
        let mut visits = vec![0u32; n];
        let mut wsum = vec![0.0f32; n];
        let mut total = 0u32;
        let mut root_w = 0.0f32;
        while Instant::now() < deadline {
            let best = puct_select(&priors, &visits, &wsum, total, self.params.c_puct);
            let v = self.eval_candidate(state, player, &cands[best], banking[best], depth, deadline);
            visits[best] += 1;
            wsum[best] += v;
            root_w += v;
            total += 1;
        }

        // 4. Pick the most-visited candidate (break ties by mean value).
        let mut chosen = 0usize;
        for i in 1..n {
            let better_visits = visits[i] > visits[chosen];
            let tie = visits[i] == visits[chosen];
            let qi = if visits[i] > 0 { wsum[i] / visits[i] as f32 } else { f32::MIN };
            let qc = if visits[chosen] > 0 { wsum[chosen] / visits[chosen] as f32 } else { f32::MIN };
            if better_visits || (tie && qi > qc) {
                chosen = i;
            }
        }

        // Candidate search normally decides the tempo tradeoff.  Two cases
        // are not tempo tradeoffs, though: repeated real breaches mean the
        // current lane has already falsified our defense, and a large SP bank
        // is immediately convertible into board control.  Make those guards
        // deterministic so a stale learned prior cannot keep choosing pass
        // after the evidence has arrived (especially under a short clock).
        let breach_total: f32 = self.breach_heat.iter().sum();
        let mut deployment = if state.turn == 0 {
            // The opening is simultaneous and there is no opponent identity
            // in the input.  A universal mobile cover is therefore safer
            // than allowing a stale policy prior to donate the first five HP.
            candidates::opening_guard(state, self.config, player)
        } else {
            cands[chosen].clone()
        };

        if state.turn > 0 {
            // SP defense and MP offense are independent resource decisions.
            // The old else-if chain made a reactive build suppress the tempo
            // guard entirely; sustained enemy pressure could therefore keep
            // us at zero mobile deployments while MP grew past twenty. Keep
            // any chosen spawns when replacing only the defensive build half.
            if breach_total >= 1.5
                && state.sp[player] >= self.config.base[engine::config::TURRET].cost_sp
            {
                let spawns = deployment.spawns;
                deployment =
                    candidates::reactive_reinforce(state, self.config, player, &self.breach_heat);
                deployment.spawns = spawns;
            } else if state.sp[player] >= FORCE_REINFORCE_SP
                && deployment.builds.is_empty()
            {
                let spawns = deployment.spawns;
                deployment = candidates::reinforce(state, self.config, player);
                deployment.spawns = spawns;
            }

            if state.mp[player] >= FORCE_TEMPO_MP && !has_offense(&deployment) {
            // Prefer the best explored offensive option.  Very short live
            // clocks can expire before any offensive arm is visited, so fall
            // back to the highest-prior offensive candidate.  The final
            // bounded wave is only a safety net for a malformed candidate
            // menu; it deliberately retains MP rather than going all-in.
            let mut offense = None;
            for i in 0..n {
                if !has_offense(&cands[i]) || visits[i] == 0 {
                    continue;
                }
                let q = wsum[i] / visits[i] as f32;
                if offense.map(|(_, best_q)| q > best_q).unwrap_or(true) {
                    offense = Some((i, q));
                }
            }
            let attack = if let Some((i, _)) = offense {
                cands[i].clone()
            } else if let Some((i, _)) = cands
                .iter()
                .enumerate()
                .filter(|(_, dep)| has_offense(dep))
                .max_by(|(ia, _), (ib, _)| {
                    priors[*ia]
                        .partial_cmp(&priors[*ib])
                        .unwrap_or(std::cmp::Ordering::Equal)
                })
            {
                cands[i].clone()
            } else {
                let units = if state.mp[player] >= 16.0 { 14 } else { 10 };
                candidates::tempo_scout_wave(state, self.config, player, state.turn % 2 == 0, units)
            };
            // `deployment` may already contain the reactive/reinforcement SP
            // build. Replace interceptor/pass spawns with the selected attack;
            // do not merge them, which could overspend MP.
            deployment.spawns = attack.spawns;
            }
        }
        strip_unpaired_support_investment(&mut deployment, state);

        // Visited candidates + their mean value become Q-head training
        // targets (the search's own one-step estimate the Q-head amortizes).
        let candidates: Vec<(Deployment, f32)> = (0..n)
            .filter(|&i| visits[i] > 0)
            .map(|i| (cands[i].clone(), wsum[i] / visits[i] as f32))
            .collect();

        SearchResult {
            deployment,
            simulations: total,
            root_value: if total > 0 { root_w / total as f32 } else { 0.0 },
            root_visits: Vec::new(),
            candidates,
        }
    }

    /// Builds the deduplicated candidate set for one turn: strategic
    /// templates + policy-net samples + a bank/pass option. Also returns, per
    /// candidate, whether it is a *banking* move (no mobile units spawned
    /// this turn) -- those get a 2-turn valuation so the payoff of saving MP
    /// for a wave is visible without full-depth search.
    fn generate_candidate_set(
        &mut self,
        state: &GameState,
        player: usize,
    ) -> (Vec<Deployment>, Vec<bool>) {
        let mut cands = candidates::templates(state, self.config, player);
        if self.breach_heat.iter().any(|&v| v > 0.05) {
            cands.push(candidates::reactive_reinforce(
                state,
                self.config,
                player,
                &self.breach_heat,
            ));
        }
        const N_POLICY_SAMPLES: usize = 5;
        for _ in 0..N_POLICY_SAMPLES {
            let sampled = self.sample_policy_deployment(state, player);
            // A learned prior trained on old games can still propose an
            // isolated scout poke.  Keep its build portion (if any) but bank
            // the MP until it becomes a real wave, unless this can finish.
            cands.push(candidates::without_small_scout_dribble(
                sampled,
                state,
                self.config,
                player,
            ));
        }
        // Pure pass is a useful setup only before a meaningful wave is
        // affordable.  Leaving it in the menu forever was time-inconsistent:
        // every pass was scored as "bank now, all-in next turn", but next
        // turn the planner could promise exactly the same thing again.
        if state.mp[player] < MAX_PURE_BANK_MP {
            cands.push(Deployment::default());
        }
        let cands = candidates::dedup(cands, player);
        // A defensive build is not a promise to bank; only a literal pass is
        // eligible for the special bank-then-wave evaluation.
        let banking: Vec<bool> = cands
            .iter()
            .map(|d| d.builds.is_empty() && d.spawns.is_empty())
            .collect();
        (cands, banking)
    }

    /// Value of `state` for `player` under `depth` turns of our own best-play
    /// lookahead: run a short (fixed-visit) candidate bandit and return the
    /// value of the candidate that comes out on top. Used for the recursive
    /// leaf when max_depth > 1. Respects `deadline` (bails to the current
    /// best estimate) so deep searches can't blow the turn budget.
    fn candidate_search_value(
        &mut self,
        state: &GameState,
        player: usize,
        depth: usize,
        deadline: Instant,
    ) -> f32 {
        let (cands, banking) = self.generate_candidate_set(state, player);
        let n = cands.len();
        let priors = self.candidate_priors(state, player, &cands);
        let mut visits = vec![0u32; n];
        let mut wsum = vec![0.0f32; n];
        let budget = self.params.inner_visits.max(1);
        for t in 0..budget {
            if Instant::now() >= deadline {
                break;
            }
            let best = puct_select(&priors, &visits, &wsum, t, self.params.c_puct);
            let v = self.eval_candidate(state, player, &cands[best], banking[best], depth, deadline);
            visits[best] += 1;
            wsum[best] += v;
        }
        // Value of the state under best play = mean value of the most-visited
        // candidate (falls back to 0 if nothing was evaluated).
        let mut best = 0usize;
        for i in 1..n {
            if visits[i] > visits[best] {
                best = i;
            }
        }
        if visits[best] > 0 {
            wsum[best] / visits[best] as f32
        } else {
            0.0
        }
    }

    /// Per-candidate prior over the candidate list. Always includes a 50%
    /// uniform floor so PUCT still explores every candidate (even ones the
    /// policy would never propose). The other 50% comes from the policy's
    /// geometric-mean probability of each candidate's atomic actions and,
    /// when the weights carry a Q-head, its learned candidate value -- one
    /// extra forward pass per candidate, still far cheaper than a turn sim.
    /// Blending both (and keeping the uniform floor) keeps a freshly
    /// initialized Q-head from wrecking the prior before it has trained.
    /// Without a net, uniform.
    fn candidate_priors(
        &self,
        state: &GameState,
        player: usize,
        cands: &[Deployment],
    ) -> Vec<f32> {
        let n = cands.len().max(1);
        let uniform = 1.0 / n as f32;
        let net = match self.net {
            Some(x) => x,
            None => return vec![uniform; cands.len()],
        };
        let heat: &[f32] = if self.breach_player == Some(player) {
            &self.breach_heat
        } else {
            &[]
        };
        let input = encode(state, player, &[], &[], heat);
        let mut out = net.forward(&input);
        let mask = legal_mask(state, self.config, &PendingTurn::new(state, player), 0);
        masked_softmax(&mut out.policy_logits, &mask);
        let probs = &out.policy_logits;

        // Policy geomean weight per candidate.
        let mut geo = vec![0.0f32; cands.len()];
        for (i, c) in cands.iter().enumerate() {
            let idxs = candidates::deployment_action_indices(c, player);
            if idxs.is_empty() {
                geo[i] = probs.get(END_TURN_INDEX).copied().unwrap_or(0.0).max(1e-6);
                continue;
            }
            let mut logsum = 0.0f32;
            for a in &idxs {
                let p = probs.get(*a).copied().unwrap_or(0.0).max(1e-9);
                logsum += p.ln();
            }
            geo[i] = (logsum / idxs.len() as f32).exp();
        }
        normalize(&mut geo);

        // Learned candidate-value weight (Q-head), if present and enabled.
        let learned = if net.has_q() && self.params.use_q {
            let mut q = vec![0.0f32; cands.len()];
            let mut ranked: Vec<usize> = (0..cands.len()).collect();
            ranked.sort_by(|&a, &b| {
                geo[b]
                    .partial_cmp(&geo[a])
                    .unwrap_or(std::cmp::Ordering::Equal)
            });
            for &i in ranked.iter().take(Q_PRIOR_TOP_K) {
                let c = &cands[i];
                let builds: Vec<(usize, i32, i32)> = c
                    .builds
                    .iter()
                    .filter_map(|b| match *b {
                        BuildAction::Place { kind, x, y } => Some((kind, x, y)),
                        _ => None,
                    })
                    .collect();
                let qin = encode(state, player, &builds, &c.spawns, &self.breach_heat);
                // Map Q in [-1, 1] to a positive weight.
                q[i] = ((net.forward(&qin).q.unwrap_or(0.0) + 1.0) * 0.5).max(1e-4);
            }
            normalize(&mut q);
            Some(q)
        } else {
            None
        };

        let mut pri = vec![uniform; cands.len()];
        for i in 0..cands.len() {
            let signal = match &learned {
                Some(q) => 0.5 * geo[i] + 0.5 * q[i],
                None => geo[i],
            };
            pri[i] = 0.5 * uniform + 0.5 * signal;
        }
        // Renormalize (uniform + normalized signal already each sum to 1, but
        // guard against rounding).
        normalize(&mut pri);
        pri
    }

    /// Builds a node; also returns the value-net estimate of this position
    /// when a network is loaded (same forward pass as the priors -- never
    /// run the net twice for one node).
    fn make_node(
        &mut self,
        state: &GameState,
        pending: PendingTurn,
        min_index: usize,
        is_root: bool,
    ) -> (Node, Option<f32>) {
        let mask = legal_mask(state, self.config, &pending, min_index);
        let (mut priors, value) = self.priors(state, &pending, &mask);
        if is_root && self.params.root_noise > 0.0 {
            let eps = self.params.root_noise;
            let legal: Vec<usize> = (0..POLICY_SIZE).filter(|&i| mask[i]).collect();
            for &i in &legal {
                let noise = self.rng.next_f32();
                priors[i] = (1.0 - eps) * priors[i] + eps * noise / legal.len() as f32;
            }
            let sum: f32 = legal.iter().map(|&i| priors[i]).sum();
            if sum > 0.0 {
                for &i in &legal {
                    priors[i] /= sum;
                }
            }
        }

        // Edges sorted by prior (descending) so progressive widening can
        // consider only a prior-ranked prefix.
        let mut indexed: Vec<(usize, f32)> = (0..POLICY_SIZE)
            .filter(|&i| mask[i])
            .map(|i| (i, priors[i]))
            .collect();
        indexed.sort_by(|a, b| b.1.partial_cmp(&a.1).unwrap_or(std::cmp::Ordering::Equal));

        let actions: Vec<u32> = indexed.iter().map(|&(i, _)| i as u32).collect();
        let edge_priors: Vec<f32> = indexed.iter().map(|&(_, p)| p).collect();
        let count = actions.len();
        let _ = min_index;
        (
            Node {
                pending,
                actions,
                priors: edge_priors,
                children: vec![-1; count],
                n: vec![0; count],
                w: vec![0.0; count],
            },
            value,
        )
    }

    /// Full policy prior distribution over POLICY_SIZE, masked+normalized,
    /// plus the value estimate when a net is loaded.
    fn priors(&self, state: &GameState, pending: &PendingTurn, mask: &[bool]) -> (Vec<f32>, Option<f32>) {
        match self.net {
            Some(net) => {
                let input = encode(
                    state,
                    pending.player,
                    &pending.builds,
                    &pending.spawns,
                    &self.breach_heat,
                );
                debug_assert_eq!(input.len(), FEATURE_CHANNELS * 784);
                let mut out = net.forward(&input);
                masked_softmax(&mut out.policy_logits, mask);
                (out.policy_logits, Some(out.value))
            }
            None => {
                // Heuristic priors: bias structures toward the front line,
                // supports to the back, and give attacks real mass. Without
                // this, uniform priors over ~1500 actions spread the search
                // too thin to ever beat END_TURN's visit count.
                let mut p = vec![0.0f32; POLICY_SIZE];
                for (i, &m) in mask.iter().enumerate() {
                    if !m {
                        continue;
                    }
                    if i == END_TURN_INDEX {
                        p[i] = 40.0;
                        continue;
                    }
                    let action = Action::from_index(i, pending.player);
                    // Perspective row: distance from own back edge (0 = own
                    // back, 13 = front line).
                    let row = |y: i32| if pending.player == 0 { y } else { 27 - y };
                    p[i] = match action {
                        Action::Place { kind, y, .. } => {
                            let r = row(y);
                            match kind {
                                k if k == engine::config::TURRET => {
                                    if (11..=13).contains(&r) { 6.0 } else { 1.5 }
                                }
                                k if k == engine::config::WALL => {
                                    if r == 13 { 3.0 } else { 0.8 }
                                }
                                _ => {
                                    if r <= 10 { 2.0 } else { 0.5 } // support
                                }
                            }
                        }
                        Action::Spawn { kind, .. } => match kind {
                            k if k == engine::config::SCOUT => 3.0,
                            k if k == engine::config::DEMOLISHER => 3.0,
                            _ => 1.5,
                        },
                        Action::Upgrade { .. } => 2.0,
                        Action::Remove { .. } => 0.1,
                        Action::EndTurn => 0.0,
                    };
                }
                let sum: f32 = p.iter().sum();
                if sum > 0.0 {
                    for v in p.iter_mut() {
                        *v /= sum;
                    }
                }
                (p, None)
            }
        }
    }

    fn run_simulation(&mut self, state: &GameState, nodes: &mut Vec<Node>, node_id: usize, depth: usize) -> f32 {
        // Select edge by PUCT.
        let (edge, action_index) = {
            let node = &nodes[node_id];
            if node.actions.is_empty() {
                return self.end_turn_value(state, &node.pending.clone());
            }
            let total_n: u32 = node.n.iter().sum();
            let sqrt_total = ((total_n + 1) as f32).sqrt();
            // Progressive widening: only the top-prior prefix of edges is
            // considered, growing with visit count.
            let width = (6.0 + 2.0 * sqrt_total) as usize;
            let considered = node.actions.len().min(width);
            let mut best = 0usize;
            let mut best_score = f32::NEG_INFINITY;
            for i in 0..considered {
                let q = if node.n[i] > 0 {
                    node.w[i] / node.n[i] as f32
                } else {
                    0.0
                };
                let u = self.params.c_puct * node.priors[i] * sqrt_total / (1.0 + node.n[i] as f32);
                let score = q + u;
                if score > best_score {
                    best_score = score;
                    best = i;
                }
            }
            (best, nodes[node_id].actions[best] as usize)
        };

        let value = if action_index == END_TURN_INDEX || depth >= self.params.max_actions {
            let pending = nodes[node_id].pending.clone();
            self.end_turn_value(state, &pending)
        } else if nodes[node_id].children[edge] >= 0 {
            let child = nodes[node_id].children[edge] as usize;
            self.run_simulation(state, nodes, child, depth + 1)
        } else {
            // Expand. The node's own forward pass provides the leaf value
            // (net mode); without a net, a shallow simulated rollout.
            let action = Action::from_index(action_index, nodes[node_id].pending.player);
            let mut pending = nodes[node_id].pending.clone();
            pending.apply(state, self.config, action);
            let (child, net_value) = self.make_node(state, pending, action_index, false);
            nodes.push(child);
            let child_id = nodes.len() - 1;
            nodes[node_id].children[edge] = child_id as i32;
            match net_value {
                Some(v) => v,
                None => {
                    let pending = nodes[child_id].pending.clone();
                    self.end_turn_value(state, &pending)
                }
            }
        };

        let node = &mut nodes[node_id];
        node.n[edge] += 1;
        node.w[edge] += value;
        value
    }

    /// Value of committing to `pending` now (atomic tree leaf): one-turn sim
    /// + leaf eval (depth 1).
    fn end_turn_value(&mut self, state: &GameState, pending: &PendingTurn) -> f32 {
        let my_dep = pending.to_deployment();
        self.eval_own_deployment(state, pending.player, &my_dep, 1, Instant::now())
    }

    /// Dispatches candidate evaluation: a banking move (no spawns) at depth 1
    /// gets a 2-turn rollout so the wave it enables next turn is visible;
    /// everything else uses the normal (recursive at depth>1) evaluation.
    fn eval_candidate(
        &mut self,
        state: &GameState,
        me: usize,
        my_dep: &Deployment,
        banking: bool,
        depth: usize,
        deadline: Instant,
    ) -> f32 {
        if banking && depth <= 1 {
            self.eval_bank_then_wave(state, me, my_dep, deadline)
        } else {
            self.eval_own_deployment(state, me, my_dep, depth, deadline)
        }
    }

    /// Cheap multi-turn valuation for a banking move (build/hold, no attack):
    /// hold for `bank_wave_turns - 1` turns (accumulating MP, building defense
    /// each turn), then all-in the accumulated MP as a wave, and evaluate the
    /// result. Costs `bank_wave_turns` sims vs 1 for a one-ply eval, so
    /// banking's payoff is visible without full-depth recursion.
    fn eval_bank_then_wave(
        &mut self,
        state: &GameState,
        me: usize,
        bank_dep: &Deployment,
        _deadline: Instant,
    ) -> f32 {
        let opp = 1 - me;
        let n = self.params.bank_wave_turns.max(2);
        let mut s = state.clone();

        // Hold turns: turn 0 is the actual candidate; later hold turns build
        // whatever defense is affordable and keep banking MP.
        for t in 0..(n - 1) {
            let my = if t == 0 {
                bank_dep.clone()
            } else {
                crate::candidates::defensive(&s, self.config, me)
            };
            let od = self.sample_opponent_deployment(&s, opp);
            let mut next = s.clone();
            if me == 0 {
                self.sim.simulate_turn(&mut next, &my, &od, None);
            } else {
                self.sim.simulate_turn(&mut next, &od, &my, None);
            }
            if next.health[me] <= 0.0 {
                return -1.0;
            }
            if next.health[opp] <= 0.0 {
                return 1.0;
            }
            s = next;
        }

        // Wave turn: try a few realistic waves with the accumulated MP
        // (scouts from center, demolishers from either corner) and take the
        // best -- the bot would send its strongest wave, so banking's value
        // is that best wave, not a single random rush.
        let waves = crate::candidates::wave_options(&s, self.config, me);
        let mut best = f32::NEG_INFINITY;
        for wave in &waves {
            let od = self.sample_opponent_deployment(&s, opp);
            let mut s2 = s.clone();
            if me == 0 {
                self.sim.simulate_turn(&mut s2, wave, &od, None);
            } else {
                self.sim.simulate_turn(&mut s2, &od, wave, None);
            }
            let v = if s2.health[opp] <= 0.0 && s2.health[me] <= 0.0 {
                0.0
            } else if s2.health[opp] <= 0.0 {
                1.0
            } else if s2.health[me] <= 0.0 {
                -1.0
            } else {
                match self.net {
                    Some(net) => {
                        let input = encode(&s2, me, &[], &[], &self.breach_heat);
                        0.6 * net.forward(&input).value + 0.4 * static_eval(&s2, me, self.config)
                    }
                    None => static_eval(&s2, me, self.config),
                }
            };
            best = best.max(v);
        }
        best
    }

    /// Value of committing `my_dep` for `me` this turn: sample an opponent
    /// reply, simulate the full action phase, and evaluate the resulting
    /// next-turn state (+1/-1 on a decisive result). With `depth > 1`, the
    /// resulting state is scored by recursively searching our best response
    /// (`candidate_search_value`) instead of the value net -- multi-turn
    /// lookahead. `deadline` bounds that recursion. Shared by the atomic tree
    /// and the flat/recursive candidate search.
    pub fn eval_own_deployment(
        &mut self,
        state: &GameState,
        me: usize,
        my_dep: &Deployment,
        depth: usize,
        deadline: Instant,
    ) -> f32 {
        let opp = 1 - me;
        let opp_dep = self.sample_opponent_deployment(state, opp);

        let mut next = state.clone();
        if me == 0 {
            self.sim.simulate_turn(&mut next, my_dep, &opp_dep, None);
        } else {
            self.sim.simulate_turn(&mut next, &opp_dep, my_dep, None);
        }

        if next.health[opp] <= 0.0 && next.health[me] <= 0.0 {
            return 0.0;
        }
        if next.health[opp] <= 0.0 {
            return 1.0;
        }
        if next.health[me] <= 0.0 {
            return -1.0;
        }

        // Multi-turn lookahead: score the resulting state by our best reply
        // next turn rather than the static leaf. Falls back to the leaf when
        // the deadline is already hit.
        if depth > 1 && Instant::now() < deadline {
            return self.candidate_search_value(&next, me, depth - 1, deadline);
        }

        match self.net {
            Some(net) => {
                // Blend the learned value with the static material/hp eval.
                // The net is sharper positionally but over-optimistic on
                // boards outside its training distribution; the static eval
                // is blind to structure quality but cannot be fooled about a
                // health/material deficit.
                let input = encode(&next, me, &[], &[], &self.breach_heat);
                let nv = net.forward(&input).value;
                0.6 * nv + 0.4 * static_eval(&next, me, self.config)
            }
            None => static_eval(&next, me, self.config),
        }
    }

    /// Samples the opponent's imagined reply according to `opp_model`. During
    /// the scripted curriculum this is the actual sparring partner (best
    /// response); otherwise it falls back to sampling from the policy net.
    /// The opponent MUST attack in imagination -- otherwise defenses have
    /// zero simulated value and the search turtles into passivity.
    pub fn sample_opponent_deployment(&mut self, state: &GameState, player: usize) -> Deployment {
        match self.opp_model {
            OppModel::Rush => {
                crate::scripted::rush_deployment(state, player, self.config, &mut self.rng)
            }
            OppModel::Starter => {
                let seed = self.rng.next_u64();
                crate::scripted::StarterBot::new(player, seed).deployment(state, self.config)
            }
            OppModel::NetSample => self.sample_policy_deployment(state, player),
            OppModel::Meta => {
                crate::scripted::meta_bot_deployment(state, player, self.config, &mut self.rng)
            }
            OppModel::Mixed => {
                // Per-simulation opponent sampling, weighted toward the
                // competent Meta bot (defends + attacks), with rush/starter
                // for variety and an occasional net-self, so the search
                // hedges across opponent types.
                let r = self.rng.next_f32();
                if r < 0.50 {
                    crate::scripted::meta_bot_deployment(state, player, self.config, &mut self.rng)
                } else if r < 0.75 {
                    crate::scripted::rush_deployment(state, player, self.config, &mut self.rng)
                } else if r < 0.90 {
                    let seed = self.rng.next_u64();
                    crate::scripted::StarterBot::new(player, seed).deployment(state, self.config)
                } else {
                    self.sample_policy_deployment(state, player)
                }
            }
        }
    }

    /// Samples a full deployment for `player` from the policy net (softmax
    /// sampling, sequential like the search's own action space). Without a
    /// net, a heuristic attacker: all-in mobile units on a random open edge
    /// cell. Used both to propose our own policy-driven candidates and, via
    /// `sample_opponent_deployment`'s NetSample path, to imagine the opponent.
    pub fn sample_policy_deployment(&mut self, state: &GameState, player: usize) -> Deployment {
        let net = match self.net {
            Some(n) => n,
            None => return self.heuristic_attack(state, player),
        };
        // ONE forward pass; the whole deployment is sampled from that single
        // policy distribution, re-checking legality as resources deplete.
        // (Re-running the net after every placement was the single biggest
        // slowdown in early profiling: up to 40 forwards per END_TURN visit.)
        let mut pending = PendingTurn::new(state, player);
        let mask = legal_mask(state, self.config, &pending, 0);
        let input = encode(state, player, &[], &[], &self.breach_heat);
        let mut out = net.forward(&input);
        masked_softmax(&mut out.policy_logits, &mask);
        let probs = &mut out.policy_logits;

        let mut taken = 0usize;
        let mut attempts = 0usize;
        while taken < self.params.max_opponent_actions && attempts < 200 {
            attempts += 1;
            let total: f32 = probs.iter().sum();
            if total <= 1e-9 {
                break;
            }
            let r = self.rng.next_f32() * total;
            let mut acc = 0.0f32;
            let mut chosen = END_TURN_INDEX;
            for (i, &p) in probs.iter().enumerate() {
                if p <= 0.0 {
                    continue;
                }
                acc += p;
                if r <= acc {
                    chosen = i;
                    break;
                }
            }
            if chosen == END_TURN_INDEX {
                break;
            }
            let action = Action::from_index(chosen, player);
            if pending.is_legal(state, self.config, action) {
                pending.apply(state, self.config, action);
                taken += 1;
                // Non-spawn actions can't repeat; spawns can (stacking).
                if !matches!(action, Action::Spawn { .. }) {
                    probs[chosen] = 0.0;
                }
            } else {
                probs[chosen] = 0.0;
            }
        }
        pending.to_deployment()
    }

    /// Netless opponent model: dump all MP into scouts (or, 30% of the time,
    /// demolishers) on one randomly chosen unblocked spawn edge cell.
    fn heuristic_attack(&mut self, state: &GameState, player: usize) -> Deployment {
        crate::scripted::rush_deployment(state, player, self.config, &mut self.rng)
    }
}

#[cfg(test)]
mod tempo_tests {
    use super::{has_offense, strip_unpaired_support_investment, Mcts, SearchParams};
    use engine::config::Config;
    use engine::config::{DEMOLISHER, INTERCEPTOR, SCOUT};
    use engine::geometry::{idx, BOARD_CELLS};
    use engine::state::{BuildAction, Deployment, GameState, Structure};
    use std::time::Instant;

    #[test]
    fn interceptor_screen_does_not_count_as_offense() {
        let mut dep = Deployment::default();
        dep.spawns.push((INTERCEPTOR, 3, 10));
        assert!(!has_offense(&dep));
    }

    #[test]
    fn scouts_and_demolishers_count_as_offense() {
        for kind in [SCOUT, DEMOLISHER] {
            let mut dep = Deployment::default();
            dep.spawns.push((kind, 13, 0));
            assert!(has_offense(&dep));
        }
    }

    #[test]
    fn reactive_defense_cannot_suppress_high_mp_offense() {
        let raw = engine::json::parse(include_str!("../../../../game-configs.json")).unwrap();
        let config = Config::parse(&raw).unwrap();
        let mut state = GameState::initial(&config);
        state.turn = 5;
        state.sp[0] = 5.0;
        state.mp[0] = 20.0;
        let mut heat = vec![0.0; BOARD_CELLS];
        heat[idx(4, 9)] = 3.0;
        let mut search = Mcts::new(&config, None, SearchParams::default())
            .with_breach_heat(0, &heat);
        let result = search.search_candidates(&state, 0, Instant::now());
        assert!(!result.deployment.builds.is_empty(), "reactive build missing");
        assert!(has_offense(&result.deployment), "MP offense was suppressed");
    }

    #[test]
    fn supports_wait_until_the_wave_turn() {
        let raw = engine::json::parse(include_str!("../../../../game-configs.json")).unwrap();
        let config = Config::parse(&raw).unwrap();
        let mut state = GameState::initial(&config);
        state.board[idx(4, 9)] = Some(Structure {
            kind: engine::config::SUPPORT,
            owner: 0,
            health: config.base[engine::config::SUPPORT].start_health,
            upgraded: false,
            pending_removal: false,
        });
        let mut idle = Deployment {
            builds: vec![
                BuildAction::Place { kind: engine::config::SUPPORT, x: 5, y: 8 },
                BuildAction::Place { kind: engine::config::WALL, x: 6, y: 8 },
                BuildAction::Upgrade { x: 4, y: 9 },
            ],
            spawns: vec![],
        };
        strip_unpaired_support_investment(&mut idle, &state);
        assert_eq!(idle.builds, vec![BuildAction::Place {
            kind: engine::config::WALL, x: 6, y: 8
        }]);

        let mut wave = Deployment {
            builds: vec![BuildAction::Place {
                kind: engine::config::SUPPORT, x: 5, y: 8
            }],
            spawns: vec![(SCOUT, 13, 0)],
        };
        strip_unpaired_support_investment(&mut wave, &state);
        assert_eq!(wave.builds.len(), 1);
    }
}
