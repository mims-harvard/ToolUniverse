---
name: tooluniverse-cost-effectiveness
description: Health-economic / cost-effectiveness analysis (CEA) for comparing health interventions by cost and health benefit (QALYs). Build the cost-effectiveness efficiency frontier and incremental cost-effectiveness ratios (ICER), identify dominated and extendedly-dominated strategies, compute net monetary benefit (NMB) / net health benefit (NHB) and the optimal choice at a willingness-to-pay threshold, discount future costs and effects to present value, run a cohort Markov model for lifetime cost and QALYs, and run a probabilistic sensitivity analysis (PSA) producing the cost-effectiveness acceptability curve (CEAC), credible intervals, and the expected value of perfect information (EVPI). Use when asked "is this treatment cost-effective", "what is the ICER", "cost per QALY", "which strategy is best at a $50,000/QALY threshold", "net monetary benefit", "discount these future costs", "run a Markov cost-effectiveness model", "probability this is cost-effective", "cost-effectiveness acceptability curve / CEAC", "probabilistic sensitivity analysis / PSA", or "expected value of perfect information / EVPI". For health-technology assessment (HTA), pharmacoeconomics, and comparative-effectiveness decisions. NOT for individual bedside risk scores (use tooluniverse-clinical-risk-scoring), NOT for population incidence/burden measures like DALYs (use tooluniverse-epidemiological-analysis), and NOT for clinical-trial sample size (use tooluniverse-statistical-modeling power tools).
disable-model-invocation: true
---

# Cost-Effectiveness Analysis

Turn a decision between health interventions into the standard CEA outputs:
the efficiency frontier with ICERs, the cost-effective choice at a threshold,
(for chronic disease) a lifetime Markov model, and a probabilistic sensitivity
analysis of the decision. All five backing `HealthEcon_*` tools are pure-compute
(no network, no API key) and return `{status, data:{...}}`.

**The model is yours, not ours.** These tools do arithmetic on the costs,
effects, probabilities, threshold, and discount rate *you* supply — they assume
no utilities, no transition probabilities, and no threshold of their own. Garbage
in, garbage out: every input must come from your own data, a published model, or
a stated assumption.

## Step 1 — Map the question to the operation

| Question | Tool |
|---|---|
| "Which of these strategies is cost-effective / what's the ICER?" | `HealthEcon_icer` |
| "Is strategy A cost-effective vs B at threshold λ?" / "net monetary benefit?" | `HealthEcon_net_benefit` |
| "Discount these future costs / QALYs to present value" | `HealthEcon_discount` |
| "Lifetime cost and QALYs for a chronic-disease model" | `HealthEcon_markov_trace` |
| "How certain is the decision / probability cost-effective / CEAC / EVPI?" | `HealthEcon_psa` |

## Step 2 — The backing tools

| Tool | Required inputs | Returns |
|---|---|---|
| `HealthEcon_icer` | `strategies`: list of `{name, cost, effect}` | the cost-sorted `frontier` with each option's `icer_vs_previous_frontier`, `dominated` and `extended_dominated` lists; with `wtp`, the `net_monetary_benefit` per strategy and the `optimal_strategy` |
| `HealthEcon_net_benefit` | `cost`, `effect`, `wtp` | `nmb` (=wtp·effect−cost), `nhb` (=effect−cost/wtp); with `comparator_cost`+`comparator_effect`, the incremental `icer`, `incremental_nmb`, and `cost_effective_at_wtp` |
| `HealthEcon_discount` | `cashflows` (per period), `rate` | `present_value` and per-period discounted values; `first_period` = 0 (flow now) or 1 (end of first period) |
| `HealthEcon_markov_trace` | `transition_matrix` (rows sum to 1), `initial`, `state_costs`, `state_utilities`, `cycles` | `total_discounted_cost`, `total_discounted_qaly`; optional `discount_rate` (default 0.03), `cycle_length_years`, `half_cycle_correction`, `return_trace` |
| `HealthEcon_psa` | `strategies` where each `cost`/`effect` is a number **or** a distribution `{dist, ...}`; plus `wtp_values`/`wtp_range` and/or a single `wtp` | the `ceac` (per-threshold probability each strategy is cost-effective, the optimal strategy, and `evpi`), and at a single `wtp` the per-strategy `mean_nmb` with 95% credible interval and the incremental NMB versus `baseline`. Set `seed` and `iterations` (default 1000) |

`effect` is almost always in **QALYs** (quality-adjusted life years); keep cost and
effect units consistent across every strategy in one analysis.

### Picking a willingness-to-pay threshold λ

λ is a **policy choice, not a tool default** — but these are the values most often
cited, as a starting point to state and justify (always name the one you used):

| Jurisdiction / body | Commonly cited threshold (per QALY) |
|---|---|
| UK (NICE) | £20,000–£30,000 |
| US (common decision rules; ICER reference range) | $50,000–$150,000 |
| WHO-CHOICE (legacy "1–3× GDP per capita"; now discouraged as a hard rule) | ~1–3× GDP per capita |
| Many high-income payers (opportunity-cost estimates) | often **below** the headline figures above |

These are conventions and the literature on them is contested; cite your source and,
when the decision is close to λ, report the verdict across a range rather than one point.

## Step 3 — Compute

```bash
# Efficiency frontier across competing strategies, optimal choice at $50k/QALY
tu run HealthEcon_icer '{"operation":"icer","strategies":[{"name":"Standard of care","cost":5000,"effect":4.0},{"name":"New drug","cost":35000,"effect":5.0},{"name":"New drug + adjunct","cost":60000,"effect":5.3}],"wtp":50000}'

# Incremental decision for one strategy vs a comparator
tu run HealthEcon_net_benefit '{"operation":"net_benefit","cost":35000,"effect":5.0,"wtp":50000,"comparator_cost":5000,"comparator_effect":4.0}'

# Discount a stream of future costs (3%/yr, first cost at end of year 1)
tu run HealthEcon_discount '{"operation":"discount","cashflows":[1000,1000,1000],"rate":0.03,"first_period":1}'

# Cohort Markov model: lifetime discounted cost and QALYs
tu run HealthEcon_markov_trace '{"operation":"markov_trace","transition_matrix":[[0.9,0.1],[0,1]],"initial":[1,0],"state_costs":[2000,0],"state_utilities":[0.8,0],"cycles":20,"discount_rate":0.03}'

# Probabilistic sensitivity analysis: CEAC + EVPI over a WTP grid, plus a credible
# interval at $50k. Costs ~ gamma, effects ~ normal (give YOUR fitted parameters).
tu run HealthEcon_psa '{"operation":"psa","seed":42,"iterations":10000,"strategies":[{"name":"SoC","cost":{"dist":"gamma","shape":100,"scale":50},"effect":{"dist":"normal","mean":4.0,"sd":0.3}},{"name":"New","cost":{"dist":"gamma","shape":49,"scale":714.3},"effect":{"dist":"normal","mean":5.0,"sd":0.6}}],"wtp_range":{"min":0,"max":100000,"step":10000},"wtp":50000,"baseline":"SoC"}'
```

### Characterising decision uncertainty with PSA

A single ICER is a point estimate; `HealthEcon_psa` propagates your parameter
*distributions* to say how confident the decision is. Supply each uncertain input
as a distribution object — the conventional choices are **gamma** or **lognormal**
for costs (non-negative, right-skewed), **beta** for utilities and probabilities
(bounded 0–1), and **normal** for log-scale or already-transformed effects — using
parameters *you* fitted to your own data or a published model.

- **CEAC** (`ceac[].prob_cost_effective`): the probability each strategy has the
  highest net benefit at that λ. Read where the curve for your preferred option
  rises past the threshold you care about (e.g. 0.95).
- **EVPI** (`ceac[].evpi`): the expected cost of being wrong — the per-decision
  value of eliminating all uncertainty. It peaks near the λ where the decision is
  closest to a coin-flip; a high EVPI there argues for more research before
  committing. Multiply by the affected population for population EVPI.
- **Credible interval** (`at_wtp.net_monetary_benefit[].nmb_ci_95` and the
  incremental interval vs `baseline`): the 2.5–97.5th percentile of NMB across
  iterations. An incremental interval that spans 0 means cost-effectiveness is not
  statistically resolved at that λ even if the mean is positive.

Set `seed` for a reproducible run and raise `iterations` (default 1000; 10,000+ for
a smooth CEAC) until the curve stops moving.

## Step 4 — Interpret

**ICER** = ΔCost / ΔEffect between two strategies on the frontier = the extra
dollars per extra QALY. Compare it to the **willingness-to-pay threshold** λ
(commonly $50,000–$150,000/QALY in the US, or a country-specific value — a policy
choice, not a tool default):
- ICER **< λ** → the more effective strategy is cost-effective (adopt it).
- ICER **> λ** → the extra benefit costs more than you're willing to pay (keep the cheaper one).

**Dominance** (printed by `HealthEcon_icer`):
- **Dominated (strong)**: another strategy costs no more *and* is no less effective — never choose it.
- **Extendedly dominated**: a blend of two other strategies gives more health per dollar (its ICER is out of order) — drop it before comparing ICERs.
Only non-dominated strategies carry a meaningful ICER.

**Net monetary benefit** NMB = λ·effect − cost puts every strategy on one dollar
scale at a chosen λ; the **highest NMB is optimal**, and it agrees with the ICER
rule while being easier to rank across many strategies. A positive **incremental
NMB** means cost-effective at that λ.

**Discounting** brings future costs and health to present value (future QALYs and
dollars are conventionally discounted, often at 3%/yr); report the rate you used.

**Markov trace** sums per-cycle cost and QALYs over the cohort as it moves through
health states, discounted — use it for chronic/progressive disease where a simple
one-shot cost/effect isn't enough. Decide `half_cycle_correction` and the discount
rate explicitly; they are conventions, not defaults to hide.

## Worked example — new drug vs standard of care

Standard of care costs $5,000 for 4.0 QALYs; a new drug costs $35,000 for 5.0 QALYs.

```bash
tu run HealthEcon_net_benefit '{"operation":"net_benefit","cost":35000,"effect":5.0,"wtp":50000,"comparator_cost":5000,"comparator_effect":4.0}'
# -> incremental_cost 30000, incremental_effect 1.0, icer 30000, incremental_nmb 20000, cost_effective_at_wtp true
```

**Interpretation.** ICER = $30,000/QALY. At a $50,000/QALY threshold that is below
λ, so the new drug is cost-effective; the incremental NMB of +$20,000 says the same
in dollar terms. At a stricter λ = $25,000/QALY the ICER would exceed the threshold
and standard of care would be preferred — always state the threshold you judged
against, because the verdict depends on it.

## Completeness checklist
- [ ] Costs and effects use consistent units across all strategies (effect usually QALYs)
- [ ] Threshold λ stated explicitly and justified (it is a policy choice, not a default)
- [ ] Dominated / extendedly-dominated strategies identified and excluded before ranking ICERs
- [ ] ICER (or NMB) reported with the adopt/reject decision at the stated λ
- [ ] Future costs and effects discounted (rate stated) when the horizon is multi-year
- [ ] Decision uncertainty characterised when inputs are uncertain: run `HealthEcon_psa` and report the CEAC probability at the stated λ and an incremental credible interval, not just the point ICER
- [ ] For a Markov model: transition rows sum to 1, discount rate and half-cycle choice stated, source of each probability/utility/cost cited
- [ ] Limitations stated (see below)

## Limitations
- **The model is the caller's.** Results are only as good as the costs, utilities, probabilities, and threshold supplied — this skill does not supply or validate them.
- **Threshold is a value judgment.** Cost-effectiveness is defined relative to a willingness-to-pay that varies by payer and country; never present a verdict without the threshold it rests on.
- **Uncertainty needs distributions you supply.** `icer`, `net_benefit`, `discount` and `markov_trace` give point estimates; `HealthEcon_psa` turns parameter uncertainty into the CEAC, EVPI and credible intervals — but only from the cost/effect *distributions you provide*. It samples independent strategy-level cost and effect draws; correlated parameters (e.g. a Dirichlet over transition probabilities) or a full Markov PSA must be assembled by sampling your own parameter sets and calling the tool per draw.
- **QALYs embed value choices** (the utility weights) and have known equity limitations; report the perspective (healthcare-sector vs societal) and the source of the utilities.
- Not a substitute for a full HTA submission, local reimbursement rules, or expert health-economic review.
