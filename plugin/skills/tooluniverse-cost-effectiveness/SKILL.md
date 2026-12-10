---
name: tooluniverse-cost-effectiveness
description: Health-economic / cost-effectiveness analysis (CEA) for comparing health interventions by cost and health benefit (QALYs). Build the cost-effectiveness efficiency frontier and incremental cost-effectiveness ratios (ICER), identify dominated and extendedly-dominated strategies, compute net monetary benefit (NMB) / net health benefit (NHB) and the optimal choice at a willingness-to-pay threshold, discount future costs and effects to present value, and run a cohort Markov model for lifetime cost and QALYs. Use when asked "is this treatment cost-effective", "what is the ICER", "cost per QALY", "which strategy is best at a $50,000/QALY threshold", "net monetary benefit", "discount these future costs", or "run a Markov cost-effectiveness model". For health-technology assessment (HTA), pharmacoeconomics, and comparative-effectiveness decisions. NOT for individual bedside risk scores (use tooluniverse-clinical-risk-scoring), NOT for population incidence/burden measures like DALYs (use tooluniverse-epidemiological-analysis), and NOT for clinical-trial sample size (use tooluniverse-statistical-modeling power tools).
disable-model-invocation: true
---

# Cost-Effectiveness Analysis

Turn a decision between health interventions into the standard CEA outputs:
the efficiency frontier with ICERs, the cost-effective choice at a threshold, and
(for chronic disease) a lifetime Markov model. All four backing `HealthEcon_*`
tools are pure-compute (no network, no API key) and return
`{status, data:{...}}`.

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

## Step 2 — The backing tools

| Tool | Required inputs | Returns |
|---|---|---|
| `HealthEcon_icer` | `strategies`: list of `{name, cost, effect}` | the cost-sorted `frontier` with each option's `icer_vs_previous_frontier`, `dominated` and `extended_dominated` lists; with `wtp`, the `net_monetary_benefit` per strategy and the `optimal_strategy` |
| `HealthEcon_net_benefit` | `cost`, `effect`, `wtp` | `nmb` (=wtp·effect−cost), `nhb` (=effect−cost/wtp); with `comparator_cost`+`comparator_effect`, the incremental `icer`, `incremental_nmb`, and `cost_effective_at_wtp` |
| `HealthEcon_discount` | `cashflows` (per period), `rate` | `present_value` and per-period discounted values; `first_period` = 0 (flow now) or 1 (end of first period) |
| `HealthEcon_markov_trace` | `transition_matrix` (rows sum to 1), `initial`, `state_costs`, `state_utilities`, `cycles` | `total_discounted_cost`, `total_discounted_qaly`; optional `discount_rate` (default 0.03), `cycle_length_years`, `half_cycle_correction`, `return_trace` |

`effect` is almost always in **QALYs** (quality-adjusted life years); keep cost and
effect units consistent across every strategy in one analysis.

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
```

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
- [ ] For a Markov model: transition rows sum to 1, discount rate and half-cycle choice stated, source of each probability/utility/cost cited
- [ ] Limitations stated (see below)

## Limitations
- **The model is the caller's.** Results are only as good as the costs, utilities, probabilities, and threshold supplied — this skill does not supply or validate them.
- **Threshold is a value judgment.** Cost-effectiveness is defined relative to a willingness-to-pay that varies by payer and country; never present a verdict without the threshold it rests on.
- **Deterministic only.** These tools give point estimates. Decision uncertainty (probabilistic sensitivity analysis, cost-effectiveness acceptability curves, confidence/credible intervals) requires sampling the inputs — run the tool across your sampled parameter sets to build that distribution.
- **QALYs embed value choices** (the utility weights) and have known equity limitations; report the perspective (healthcare-sector vs societal) and the source of the utilities.
- Not a substitute for a full HTA submission, local reimbursement rules, or expert health-economic review.
