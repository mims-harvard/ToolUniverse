---
name: setup-rxn-sandbox-remote-tool
description: Set up, launch, validate, and troubleshoot the IBM RXN (rxn-sandbox) ToolUniverse remote tool for reaction prediction and retrosynthesis, and optionally relay it through ToolUniverse Connect. Use when deploying or auditing this implementation.
---

# Set up IBM RXN (rxn-sandbox) as a remote tool

IBM's hosted RXN for Chemistry service ended on 2026-10-28 and has no hosted
successor. IBM published the same two predictions as a self-hosted release,
[rxn4chemistry/rxn-sandbox](https://github.com/rxn4chemistry/rxn-sandbox),
OpenMDW-1.1 with the Pistachio 2025Q2 checkpoints included. This provider
serves them from a checkout the operator makes once; it downloads nothing at
request time.

> **Sharing this model for a user, not developing it?** Follow the `tooluniverse-share-computer` guide; no ToolUniverse source checkout is needed. The model runs in its own Python environment, with its dependencies:
>
> ```bash
> ~/.local/bin/uv venv --python 3.12 ~/.tooluniverse/envs/rxn-sandbox
> curl -fsSL -o ~/.tooluniverse/envs/rxn-sandbox-tooluniverse.txt https://connect.aiscientist.tools/install-requirements.txt
> curl -fsSL -o ~/.tooluniverse/envs/rxn-sandbox-requirements.txt https://raw.githubusercontent.com/mims-harvard/ToolUniverse/main/src/tooluniverse/remote/rxn_sandbox/requirements.txt
> ~/.local/bin/uv pip install --python ~/.tooluniverse/envs/rxn-sandbox/bin/python -r ~/.tooluniverse/envs/rxn-sandbox-tooluniverse.txt -r ~/.tooluniverse/envs/rxn-sandbox-requirements.txt
> ~/.local/bin/tu remote check rxn-sandbox --python ~/.tooluniverse/envs/rxn-sandbox/bin/python   # lists anything still missing
> ~/.local/bin/tu serve --allow rxn-sandbox --python ~/.tooluniverse/envs/rxn-sandbox/bin/python --share --detach --name "<computer name>" --service https://tooluniverse-backend.onrender.com
> ```
>
> The check will report `RXN_SANDBOX_DIR` as missing until the checkout below exists and that variable names it. Set it in the same shell before `tu serve`.
>
> The rest of this guide is for developers working from the ToolUniverse source, and for diagnosing problems with this model.

> Validation status (2026-12-29): working CPU deployment on Linux aarch64 (NVIDIA GB10 host), Python 3.12, upstream commit `d56aad2`, `RXN_SANDBOX_DEVICE=cpu`. Both operations answered over the live MCP endpoint on 8065 and discovery listed exactly the two. Acetic anhydride plus salicylic acid returned aspirin at confidence 0.9932; aspirin's retrosynthesis returned five accepted precursor sets led by acetic anhydride plus salicylic acid plus sulfuric acid at 0.9166. That is the textbook route, which is a sanity check and **not an accuracy benchmark — none was run here**. Both results agree digit for digit with upstream's own `product_prediction_body` and `retro_prediction_body` invoked directly, which is runtime-equivalence evidence only. The published schema refused an out-of-range `topn` and an unknown field at the boundary. Warm latency with eight torch threads: forward 0.54-0.62 s, single-step retrosynthesis 6.0-7.1 s at the default beam width; with upstream's single-thread default the same retrosynthesis took 9.4-25.8 s. Resident memory settles at 0.70-0.72 GB, so this provider does not fit the 512 MB hosted service and is not intended to. **The GPU path is unvalidated here**, as are concurrency, cancellation, saturation, soak and recovery; one prediction holds a provider-wide lock, so a second caller waits. Upstream's multi-step retrosynthesis tree is not exposed, because upstream times it in minutes to hours. Public publication and independent-caller authorization/isolation were not tested; keep this deployment private.

## Prerequisites

- Run from the ToolUniverse repository root on Linux with Python 3.12.3.
- CPU is sufficient and is what was measured. A CUDA card is used when torch sees one and `RXN_SANDBOX_DEVICE` does not say `cpu`; that path is unmeasured here.
- About 10 GB of free disk for the checkout and the Python environment; the two checkpoints are 155 MB each.
- Git LFS. The checkpoints are LFS objects and a clone without it leaves pointer files.
- Keep provider data, weights, caches, and credentials outside Git.
- Bind to loopback. A non-loopback bind requires TOOLUNIVERSE_API_TOKEN; never put it in arguments or results.

Run the standard-library contract check before downloading large dependencies:

~~~bash
python scripts/remote_validation/setup_skill_preflight.py --implementation rxn-sandbox
~~~

After exporting provider resources, add `--check-provider-env`. After the
server starts, add `--live` to verify the exact MCP tool set without running
the model. Before sharing, add `--check-connect-prereqs`; this reports only
whether a key is set and never prints its value.

## Create an isolated environment

~~~bash
python3 -m venv .venvs/rxn-sandbox
. .venvs/rxn-sandbox/bin/activate
python -m pip install --upgrade pip
python -m pip install -e . fastmcp
python -m pip install -r src/tooluniverse/remote/rxn_sandbox/requirements.txt
~~~

That requirements file is upstream's own `worker/requirements.txt` plus `six`,
which upstream omits and without which the checkout fails at import. Package
and network-dependent commands must be rerun in a clean environment before
marking this skill complete.

## Obtain the checkout and the weights

~~~bash
git lfs install
git clone https://github.com/rxn4chemistry/rxn-sandbox.git ~/rxn-sandbox
cd ~/rxn-sandbox && git checkout d56aad22564a904a2fc737460adfbf0d4c4e9ac2
sha256sum models/forward/Pistachio2025Q2-Forward.ckpt \
          models/retrosynthesis/Pistachio2025Q2-Retro.ckpt \
          vocab/Pistachio2025Q2.txt
export RXN_SANDBOX_DIR=~/rxn-sandbox
~~~

At that commit the digests are
`def72338009f6f82c4d64a55ed3c488cf3029e72f0a10c308d322e59257a10fe`,
`13d7fc03a9e4637ed19e18868de84dc86cdfc7764681604157d5a9796c30ba9c` and
`e23cb36424036dc8834cd8b9084507882206a1906e96695170edd54240bcae49`. The server
reports the checkpoint digest with every answer and never refuses on it, so a
later upstream release is usable and traceable. Pin the commit: the provider
imports upstream's `worker/` code, and upstream's retrosynthesis ranking
deserializes an SCScore NumPy pickle from inside the checkout.

## Authorize once, then share with one short command

After installing dependencies, exporting `RXN_SANDBOX_DIR`, and installing the
pinned relay SDK described under Connect below, run from the repository root.
Log in only once per machine (and again after key rotation):

~~~bash
tu remote login
# Or import an existing protected 0600 file without sourcing it:
tu remote login --env-file /path/to/tooluniverse-service.env
~~~

Then each private share is one short command:

~~~bash
tu remote share rxn-sandbox
~~~

By default, `tu remote login` requests a short-lived device code, opens the
TU Platform approval page, and polls until the signed-in user approves. No key
copy/paste is required. On a headless machine, add `--no-browser` and open the
printed link elsewhere. The CLI exchanges the approval for a computer-only key,
verifies `/remote-servers/preflight`, stores it in a local 0600 config file, and
never displays it.

The share command runs environment and TU Platform preflights, starts or reuses
the exact loopback endpoint, validates discovery, and keeps the relay in the
foreground until Ctrl-C. It automatically uses the reviewed Python, name,
and worker count. Override them only when needed:

~~~bash
tu remote share rxn-sandbox --name my-rxn-remote --workers 1
~~~

Use `tu remote check rxn-sandbox` for a non-sharing readiness check and
`tu remote run rxn-sandbox` for a local-only foreground server.

In an interactive terminal, sharing automatically starts the same browser flow
when the key is missing, expired, or revoked. A malformed or revoked explicit
`TOOLUNIVERSE_SERVICE_KEY` fails fast instead of being silently replaced; unset
or correct it, then run `tu remote login`. Non-interactive jobs also fail fast.
Use `tu remote logout` to remove only the local copy. Use `tu remote logout --revoke` to revoke the computer-only platform connection first; the server record remains offline for owner inspection.

## Start and verify locally

~~~bash
export RXN_SANDBOX_DIR=~/rxn-sandbox
export RXN_SANDBOX_DEVICE=cpu            # optional; unset uses cuda when torch sees a card
export RXN_TORCH_NUM_THREADS=8           # upstream's worker defaults this to 1
python -m tooluniverse.remote.rxn_sandbox.rxn_sandbox_tool
~~~

The Streamable HTTP endpoint is http://127.0.0.1:8065/mcp. In a second activated shell run:

~~~bash
python - <<'PY'
import asyncio
from fastmcp import Client

async def main():
    async with Client("http://127.0.0.1:8065/mcp") as client:
        print([tool.name for tool in await client.list_tools()])

asyncio.run(main())
PY
~~~

Confirm discovery contains run_rxn_forward_prediction and run_rxn_retrosynthesis; stop on empty, duplicate, or schema-drifted discovery.

## Connect to ToolUniverse Connect

The `tuplatform-connect` relay is not yet published on PyPI. Install the reviewed public wheel below; its SHA-256 is pinned. Interactive sharing uses browser device authorization, so no key copy/paste or GitHub access is required.

~~~bash
python -m pip install fastmcp pyyaml "tuplatform-connect @ https://connect.aiscientist.tools/downloads/tuplatform_connect-0.3.0-py3-none-any.whl#sha256=3fad5eee5ecf7887a693d93ccd1aa112dc0955617a885d1fc3daded0030f9ae0"
tu doctor --forward http://127.0.0.1:8065/mcp --json
tu serve --share --forward http://127.0.0.1:8065/mcp --name validation-rxn-sandbox --workers 1
~~~

Prefer browser device authorization. For CI or migration, supply
`TOOLUNIVERSE_SERVICE_KEY` only through a protected environment or use
`tu remote login --manual-key`; never put a key in shell arguments.

The authenticated 2026-08-16 Platform matrix found all 30 private owner relays online and all 41 operations discoverable; it imported each implementation it covered as unpublished owner drafts and invoked them through `/expert-sessions/{id}/test`. This implementation was added after that matrix and was not part of it: it was imported as no such draft and invoked through no such route, so none of that evidence covers it and independent-caller authorization/isolation is untested here too. Public publication, broad saturation, and persistent supervision were not tested.

## Run a verified example

Operation: run_rxn_forward_prediction

~~~json
{"reactants":"CC(=O)OC(C)=O.OC(=O)c1ccccc1O","topn":2}
~~~

Invoke the example through the live local MCP endpoint:

~~~bash
python - <<'PY'
import asyncio
import json
from fastmcp import Client

async def main():
    arguments = json.loads('''{"reactants":"CC(=O)OC(C)=O.OC(=O)c1ccccc1O","topn":2}''')
    async with Client("http://127.0.0.1:8065/mcp") as client:
        result = await client.call_tool("run_rxn_forward_prediction", arguments)
        print(result)

asyncio.run(main())
PY
~~~

Expected success shape: `reactants` echoed, `predictions` most confident first,
and the `checkpoint`/`checkpoint_sha256` that answered. The validated call
returned `CC(=O)Oc1ccccc1C(=O)O` — aspirin — at confidence 0.9932, with the
diacetylated by-product second at 0.8709. For the other operation, send
`{"product":"CC(=O)Oc1ccccc1C(=O)O","topn":5}` to `run_rxn_retrosynthesis` and
expect `candidates_accepted` at or below `candidates_generated`; zero accepted
is a real answer and means the forward model confirmed none of the proposals.
Check scientific meaning, output bounds, invalid-input behavior, and absence of
paths, secrets, and traces; no chemical-accuracy claim follows from a
successful run.

## Tune GPU and concurrency

- Use one worker. A prediction holds a provider-wide lock, so a second concurrent caller waits rather than doubling memory.
- `RXN_TORCH_NUM_THREADS` is the cheapest lever: on this host it took single-step retrosynthesis from 9.4-25.8 s at upstream's default of 1 to 6.0-7.1 s at 8.
- `num_beams` is the other one. Retrosynthesis confirms every candidate with the forward model, so its cost scales with the beam width; `num_beams: 3` answers in under two seconds and returns fewer routes.
- Measure cold start, two warm calls, then parallel levels 1, 2, 4, 8, and only 16 if memory permits; both checkpoints resident cost 0.70-0.72 GB.
- Record successes/errors, p50/p95, peak RAM/VRAM, utilization, queueing, cancellation cleanup, and recovery.

## Troubleshoot and clean up

- `ModuleNotFoundError: six` at the first call: the environment was installed from upstream's `worker/requirements.txt` instead of this provider's; reinstall from `src/tooluniverse/remote/rxn_sandbox/requirements.txt`.
- "is a Git LFS pointer rather than a checkpoint": run `git lfs install && git lfs pull` in the checkout.
- "does not look like an rxn-sandbox checkout": `RXN_SANDBOX_DIR` names a directory without `worker/tasks.py`.
- Import/executable failure: reactivate the isolated environment and reinstall its requirements.
- 401/403 on deliberate network binding: configure matching TOOLUNIVERSE_API_TOKEN bearer auth; prefer loopback plus relay.
- Stop server/relay with Ctrl-C. If installed, run `tuplatform-service uninstall --name validation-rxn-sandbox`.
- Revoke temporary keys. After confirmation, remove only .venvs/rxn-sandbox and the checkout you created; never use a broad recursive target.

Use only official upstream documentation linked by the implementation README; do not substitute third-party model mirrors.
