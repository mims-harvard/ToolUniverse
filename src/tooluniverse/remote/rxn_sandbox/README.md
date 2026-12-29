# IBM RXN reaction prediction as a ToolUniverse remote tool

IBM's hosted *RXN for Chemistry* service ended on 2026-10-28. Neither
`rxn.res.ibm.com` nor `rxn.app.accelerate.science` resolves, and there is no
hosted successor, so ToolUniverse's two RXN tools had nothing left to call.

IBM published the same capability as a self-hosted release,
[rxn4chemistry/rxn-sandbox](https://github.com/rxn4chemistry/rxn-sandbox),
under **OpenMDW-1.1 with the weights included**: transformer checkpoints
trained on Pistachio 2025Q2 for forward reaction prediction and single-step
retrosynthesis. This provider serves those two operations from a checkout an
operator makes once. Nothing is downloaded at request time.

## TOU validation and deployment status (2026-08-16)

> Validated on 2026-12-29 against upstream commit `d56aad2`, on Linux aarch64
> (NVIDIA GB10 host) with Python 3.12 and `RXN_SANDBOX_DEVICE=cpu`; **no GPU
> path was exercised and no accuracy benchmark was run here**. Both operations
> answered over the live MCP endpoint on 8065: acetic anhydride plus salicylic
> acid gave aspirin at confidence 0.9932, and aspirin's retrosynthesis returned
> five accepted precursor sets led by acetic anhydride plus salicylic acid plus
> sulfuric acid at 0.9166 — chemistry that matches the textbook route, which is
> a sanity check and not a measure of the model. Both agree digit for digit with
> upstream's own `product_prediction_body` and `retro_prediction_body` run
> directly, which is runtime-equivalence evidence only. Warm latency with eight
> torch threads: forward 0.54-0.62 s, single-step retrosynthesis 6.0-7.1 s at
> the default beam width; with upstream's own single-thread default the same
> retrosynthesis took 9.4-25.8 s. Resident memory settles at 0.70-0.72 GB, so
> **this provider cannot run inside the 512 MB hosted service and is not meant
> to**. Concurrency, cancellation, saturation, soak and recovery are unmeasured;
> a prediction holds a provider-wide lock, so a second caller waits. Upstream's
> multi-step retrosynthesis *tree* is deliberately not exposed: upstream times
> it in minutes to hours. Public publication and independent-caller
> authorization/isolation were not tested; keep this deployment private.

- Operations: `run_rxn_forward_prediction`, `run_rxn_retrosynthesis`
- Start: `python -m tooluniverse.remote.rxn_sandbox.rxn_sandbox_tool`
- Endpoint: `http://127.0.0.1:8065/mcp`
- Provider configuration: set `RXN_SANDBOX_DIR` to the rxn-sandbox checkout.
  Optional: `RXN_SANDBOX_FORWARD_CKPT`, `RXN_SANDBOX_RETRO_CKPT`,
  `RXN_SANDBOX_VOCAB` to name artifacts outside it, `RXN_SANDBOX_DEVICE`
  (`cpu` or `cuda`; unset means cuda when torch sees a card), and
  `RXN_TORCH_NUM_THREADS`, which upstream's worker defaults to 1.
- TOU check: `tu doctor --forward http://127.0.0.1:8065/mcp --json`
- Private relay: `tu serve --share --forward http://127.0.0.1:8065/mcp --name validation-rxn-sandbox --workers 1`

Non-loopback binding requires `TOOLUNIVERSE_API_TOKEN`; otherwise keep the
server on loopback. The relay requires `TOOLUNIVERSE_SERVICE_KEY`.

New-user check: `python scripts/remote_validation/setup_skill_preflight.py --implementation rxn-sandbox`.
Add `--check-provider-env` before launch, `--live` after launch, and
`--check-connect-prereqs` before sharing.

The authenticated 2026-08-16 Platform matrix found all 30 private owner relays
online and all 41 operations discoverable. It imported each implementation as
unpublished owner draft(s), configured a 120-second timeout, and invoked it
through `/expert-sessions/{id}/test`. **This implementation was added after that
matrix and was not part of it**, so none of that evidence covers it: it has
never been imported as a draft, never invoked through that route, and
independent-caller authorization/isolation is untested here as well.

See the [complete setup and verification guide](../../../../skills/setup-rxn-sandbox-remote-tool/SKILL.md).

## Authorize once, then share with one short command

After installing this provider's dependencies and the pinned Connect relay SDK,
and exporting `RXN_SANDBOX_DIR`, run once per machine (and again after key
rotation):

```bash
tu remote login
# Or import an existing protected 0600 file without sourcing it:
tu remote login --env-file /path/to/tooluniverse-service.env
```

Then each private share is:

```bash
tu remote share rxn-sandbox
```

Override the defaults only when needed:

```bash
tu remote share rxn-sandbox --name my-rxn-remote --workers 1
```

Sharing starts the browser flow when the key is missing, expired, or revoked.
Use `tu remote logout` to remove only the locally stored key.

## Prepare the checkout

The checkpoints are Git LFS objects, so a plain clone leaves pointer files
where 155 MB of weights belong. This provider refuses such a file by name
rather than letting torch fail on it.

```bash
git lfs install
git clone https://github.com/rxn4chemistry/rxn-sandbox.git ~/rxn-sandbox
cd ~/rxn-sandbox && git checkout d56aad22564a904a2fc737460adfbf0d4c4e9ac2
sha256sum models/forward/Pistachio2025Q2-Forward.ckpt \
          models/retrosynthesis/Pistachio2025Q2-Retro.ckpt \
          vocab/Pistachio2025Q2.txt
```

At commit `d56aad2` those digests are

```
def72338009f6f82c4d64a55ed3c488cf3029e72f0a10c308d322e59257a10fe  models/forward/Pistachio2025Q2-Forward.ckpt
13d7fc03a9e4637ed19e18868de84dc86cdfc7764681604157d5a9796c30ba9c  models/retrosynthesis/Pistachio2025Q2-Retro.ckpt
e23cb36424036dc8834cd8b9084507882206a1906e96695170edd54240bcae49  vocab/Pistachio2025Q2.txt
```

Every answer carries the SHA-256 of the checkpoint that produced it, so an
operator who updates the checkout can tell which weights a result came from.
The provider reports the digest and never refuses on it: upstream is free to
publish better weights, and a provider that rejected them would be wrong.

## What runs, and whose code it is

Upstream owns the chemistry. Each prediction is produced by upstream's own
`forward_reaction` and `retro_single_step`, imported from `worker/` in the
checkout. This module owns only what a long-lived server needs and a Celery
worker does not: resolving the checkout, loading each checkpoint once instead
of once per request, bounding `topn` and `num_beams`, and reporting the digest
that answered. Upstream's Celery, RabbitMQ, Redis, Jupyter and OpenWebUI
services are not used; nothing from `compose.yaml` runs.

Because upstream's code is imported, upstream's code runs — including SCScore,
whose scorer deserializes a NumPy pickle that ships inside the checkout and is
used when retrosynthesis candidates are ranked. Pinning the checkout to a
reviewed commit, as above, is what covers that; it adds no trust beyond
importing `worker/` in the first place.

## Install the dependencies

`requirements.txt` here is upstream's own `worker/requirements.txt` plus `six`,
which upstream omits: `worker/simplicity.py` imports `scscore`, which imports
`six`, and `tasks.py` imports `simplicity` at module scope, so a checkout
installed from upstream's list alone fails at import before predicting
anything. Measured on 2026-12-29 against commit `d56aad2`.

```bash
python3 -m venv .venvs/rxn-sandbox
. .venvs/rxn-sandbox/bin/activate
python -m pip install --upgrade pip
python -m pip install -e . fastmcp
python -m pip install -r src/tooluniverse/remote/rxn_sandbox/requirements.txt
export RXN_SANDBOX_DIR=~/rxn-sandbox
python -m tooluniverse.remote.rxn_sandbox.rxn_sandbox_tool
```

Upstream supports CPU and CUDA and publishes ARM64 and x86-64 as supported
architectures; this provider was measured on aarch64 CPU only.

## Cost of a call

| | warm, 8 torch threads | warm, 1 thread (upstream default) |
|---|---|---|
| `run_rxn_forward_prediction`, `topn` 1 | 0.54-0.62 s | 0.5-1.5 s |
| `run_rxn_retrosynthesis`, `topn` 5, `num_beams` 15 | 6.0-7.1 s | 9.4-25.8 s |

The first call of each kind also pays the checkpoint load and its digest. Both
checkpoints resident cost 0.70-0.72 GB of RSS. Retrosynthesis costs what it
does because upstream confirms every candidate with the forward model before
accepting it; `num_beams: 3` brings it under two seconds and returns fewer
routes.
