# External-sampling invariant

At a simultaneous public node, serialize P1 followed by an unobserving P2
infoset only as a traversal device. For traverser `i`, sample the other
player's action `a_-i ~ sigma_-i` once and evaluate every `a_i` against that
same sample. The sampled instantaneous regret is

```text
r_hat(I,a) = v_i(I,a | sampled opponent/chance prefix)
             - sum_b sigma_i(I,b) v_i(I,b | sampled prefix).
```

Because the prefix is sampled from its behavioral/chance reach, its expectation
is the ordinary counterfactual regret weighted by `pi_-i * pi_chance`; no extra
importance factor belongs in this regret update.

Average strategy is different. At a visited non-traverser infoset, the desired
realization weight is that actor's own reach `pi_j`. The sampled visit already
contains opponent/chance sampling probability `q`, so the recorded mass is

```text
(pi_j / q) * sigma_j(I,a).
```

`sampling_correction` implements this ratio, rejects zero sampled reach, and
the reach trace tests verify `correction * q == pi_j`. A chance toy with equal
expected actions verifies that the sampled regret mean is zero.

Each infoset carries its own accumulated realization weight and average-update
visit count. An infoset with zero positive accumulation has no average policy
and is omitted from artifacts rather than being normalized to an invented
uniform distribution. Independent artifacts merge the behavioral numerators
using those per-infoset weights; global solve iterations are only run
provenance and are not a valid merge weight for infosets reached at different
rates.

Iterations are transactional. Deadline/call-budget failure after a native
transition discards all pending regret and average increments from that
traversal.
