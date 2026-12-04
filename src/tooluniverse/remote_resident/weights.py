"""Reading a checkpoint onto the card, and the install-time step that makes it
readable fast.

This file is loaded BY PATH from inside a provider's own environment, for the
same reason ``worker_base.py`` is: that environment holds a pinned scientific
stack and nothing of this package. Its imports are therefore the standard
library plus ``torch``, which every torch provider already has.

WHY THIS EXISTS. Residency makes the second request cheap; it does nothing for
the first. For the torch providers the first request is dominated by reading
weights, and on the reference host that bill was 20-48x above what the bytes
cost. ESM C was the extreme case -- 171 s to put 6B parameters on a card whose
disk reads 6.3 GB/s -- and taking it apart gave four separate causes, each
measured, none of them compilation and none of them bandwidth:

  1. DTYPE ON DISK.  The checkpoint is fp32; the model runs in bf16. Stock
     stages all 23.66 GiB of fp32 in host memory and casts after. Baking the
     cast into the file on disk halves the read AND removes the staging peak,
     which is where this provider's 9.6 GiB of extra VRAM came from.

  2. ALLOCATION UNDER FRAGMENTATION.  Fresh host memory first-touches at
     4.4 GB/s when the zone is clean and 0.29 GB/s while the kernel is
     compacting, and on this host compaction FAILS 74% of the time
     (compact_fail/compact_stall = 521/706). One cold stock load was measured
     at 47.3 s with compact_stall +10764 against 11.6 s on a quiet host: the
     same code, a 4x spread, decided entirely by the kernel's mood.

  3. THE PAGE CACHE IS SELF-INFLICTED.  The 76-94 GiB of page cache on this
     box is the fleet's own weight reading, and it is what fragments the zone
     in (2) -- the same fragmentation the admission gate refuses starts on.
     O_DIRECT reads 5x faster than buffered here AND leaves nothing behind:
     measured 11.83 GiB read with 0.00 GiB added to the cache.

  4. PER-TENSOR WORK.  808 separate allocations and 808 copies out of an
     unpinned mmap run at ~1.9 GB/s. One device slab plus pinned staging runs
     at 35 GiB/s for the copy and 6.3 GB/s for the read, so the floor is the
     disk and nothing else.

Measured on the reference host for ESM C 6B, cold file every time, identical
output (mean 0.018140374, sum 3111.437012, absmax 37.238937, bitwise equal
weights):

    stock fp32, the worker's own call          171.1 s   22.7 GiB RSS  ~24 GiB cache
    baked bf16, safetensors safe_open     11.6 - 47.3 s  13.6 GiB RSS  11.8 GiB cache
    baked bf16, this loader                      3.9 s    0.9 GiB RSS      0 cache
    ... with the slab prefetched under imports    2.5 s    0.9 GiB RSS      0 cache

The last line is free: allocating the device slab costs 1.07 s of strictly
serial cudaMalloc, and a provider spends seconds importing its model package
before it can build anything. :class:`SlabPrefetch` runs the allocation on a
thread during that window.

WHAT THIS IS NOT. It is not a kernel optimisation and it changes no numbers:
the bake casts to the dtype the model would have cast to anyway, and the CPU
and CUDA bf16 casts were compared element by element (238,097,920 elements, 0
differing). One thing DOES move numbers and is the caller's job, not this
file's: a buffer computed on the CPU and then moved is not bit-equal to the
same buffer computed on the card, because transcendentals differ in the low
bits. Build the skeleton inside ``with torch.device(dev):`` -- see
:func:`load_state_dict_from` for the three details that forced themselves on
us.
"""

from __future__ import annotations

import ctypes
import errno as _errno
import hashlib
import json
import os
import threading
import time
from pathlib import Path

ALIGN = 4096  # O_DIRECT wants offset, length and buffer all aligned to this
O_DIRECT = getattr(os, "O_DIRECT", 0o40000)
MANIFEST = "baked.json"
WEIGHT_FILE = "model.safetensors"

# safetensors' dtype spelling -> torch's. Only what a checkpoint can hold.
_DTYPE_NAMES = {
    "BF16": "bfloat16",
    "F16": "float16",
    "F32": "float32",
    "F64": "float64",
    "F8_E4M3": "float8_e4m3fn",
    "F8_E5M2": "float8_e5m2",
    "I8": "int8",
    "U8": "uint8",
    "I16": "int16",
    "I32": "int32",
    "I64": "int64",
    "BOOL": "bool",
}


def _torch():
    import torch

    return torch


def dtypes():
    """{safetensors name: torch dtype} for the dtypes this torch build has."""
    torch = _torch()
    out = {}
    for name, attr in _DTYPE_NAMES.items():
        dt = getattr(torch, attr, None)
        if dt is not None:
            out[name] = dt
    return out


# ---------------------------------------------------------------- page cache


def drop_page_cache(path) -> int:
    """Ask the kernel to forget this file's pages. Returns 0 on success.

    No root needed -- POSIX_FADV_DONTNEED, unlike /proc/sys/vm/drop_caches,
    is per file and unprivileged. Used after a bake so the one-time conversion
    does not leave 24 GiB of cache behind to fragment the zone that the next
    start has to allocate from.
    """
    libc = ctypes.CDLL("libc.so.6", use_errno=True)
    fd = os.open(os.fspath(path), os.O_RDONLY)
    try:
        os.fsync(fd)
        return int(libc.posix_fadvise(fd, ctypes.c_long(0), ctypes.c_long(0), 4))
    finally:
        os.close(fd)


# ------------------------------------------------------------------- reading


class Plan:
    """What the header says, without reading a byte of tensor data.

    Cheap on purpose: a caller can learn the exact slab size it will need, and
    start allocating it, before it has imported the model package.
    """

    __slots__ = ("data_start", "entries", "nbytes", "path")

    def __init__(self, path, entries, data_start, nbytes):
        self.path = path
        self.entries = entries  # [(name, torch dtype, shape, beg, end)]
        self.data_start = data_start
        self.nbytes = nbytes

    def __len__(self):
        return len(self.entries)


def plan(path) -> Plan:
    path = Path(path)
    with open(path, "rb") as fh:
        head = fh.read(8)
        if len(head) != 8:
            raise ValueError(f"{path}: too short to be a safetensors file")
        n = int.from_bytes(head, "little")
        if n <= 0 or n > 500_000_000:
            raise ValueError(f"{path}: implausible header length {n}")
        hdr = json.loads(fh.read(n))
    hdr.pop("__metadata__", None)
    known = dtypes()
    entries = []
    for name, spec in hdr.items():
        sname = spec["dtype"]
        if sname not in known:
            raise ValueError(
                f"{path}: tensor {name!r} has dtype {sname}, which this torch "
                f"build ({_torch().__version__}) does not provide"
            )
        beg, end = spec["data_offsets"]
        entries.append((name, known[sname], tuple(spec["shape"]), beg, end))
    if not entries:
        raise ValueError(f"{path}: header declares no tensors")
    return Plan(path, entries, 8 + n, max(e[4] for e in entries))


def _aligned_for_views(plan_: Plan) -> str:
    """Can every tensor be a view into one byte slab? '' if yes, else why not.

    ``Tensor.view(dtype)`` needs the storage offset to be a multiple of the
    item size. safetensors packs tensors back to back with no padding, so a
    file written by :func:`bake` is fine, but a third-party file holding mixed
    widths can land an fp32 tensor on a 2-byte boundary.
    """
    torch = _torch()
    for name, dt, _shape, beg, _end in plan_.entries:
        isz = torch.empty(0, dtype=dt).element_size()
        if beg % isz:
            return f"{name!r} starts at byte {beg}, not a multiple of {isz}"
    return ""


class SlabPrefetch:
    """Allocate the device slab and the staging buffers on a thread.

    Worth a thread because the two costs are disjoint: cudaMalloc of the slab
    is 1.07 s of serial device work for 11.83 GiB, and the caller is about to
    spend seconds importing its model package on the CPU. Overlapping them took
    the measured weights step from 3.87 s to 2.47 s.

    Any exception is kept and re-raised in :meth:`wait`, in the caller's own
    thread, so a failure to allocate is never silent.
    """

    def __init__(self, nbytes: int, device="cuda", chunk_mib: int = 64, nbuf: int = 3):
        self.nbytes = int(nbytes)
        self.device = device
        self.chunk = int(chunk_mib) * 1024 * 1024
        if self.chunk % ALIGN:
            raise ValueError(f"chunk_mib must be a whole number of {ALIGN}-byte pages")
        self.nbuf = int(nbuf)
        self.slab = None
        self.bufs = None
        self.error = None
        self.seconds = 0.0
        self._thread = threading.Thread(target=self._run, name="tu-slab", daemon=True)
        self._thread.start()

    def _run(self):
        t0 = time.perf_counter()
        try:
            torch = _torch()
            torch.cuda.init()
            dev = torch.device(self.device)
            self.slab = torch.empty(self.nbytes, dtype=torch.uint8, device=dev)
            self.bufs = [
                torch.empty(self.chunk, dtype=torch.uint8, pin_memory=True)
                for _ in range(self.nbuf)
            ]
            torch.cuda.synchronize(dev)
        except BaseException as exc:  # noqa: BLE001 - re-raised in wait()
            self.error = exc
        finally:
            self.seconds = time.perf_counter() - t0

    def wait(self):
        self._thread.join()
        if self.error is not None:
            raise self.error
        return self.slab, self.bufs


def read_into(plan_: Plan, slab, bufs, device="cuda", direct=True):
    """Fill ``slab`` from the file and return {name: tensor view into it}.

    One side stream entered once, one reusable event per staging buffer, no
    per-chunk context manager: with ~190 chunks the per-chunk Python was itself
    worth 1.4 s of the measured time.
    """
    torch = _torch()
    dev = torch.device(device)
    chunk = bufs[0].numel()
    nbuf = len(bufs)
    views = [memoryview(b.numpy()) for b in bufs]
    stream = torch.cuda.Stream(device=dev)
    events = [torch.cuda.Event() for _ in range(nbuf)]
    armed = [False] * nbuf

    flags = os.O_RDONLY | (O_DIRECT if direct else 0)
    fd = os.open(os.fspath(plan_.path), flags)
    try:
        fsize = os.fstat(fd).st_size
        end_file = plan_.data_start + plan_.nbytes
        if end_file > fsize:
            raise ValueError(
                f"{plan_.path}: header claims {end_file} bytes, file has {fsize}"
            )
        # Start at the aligned page that contains the first data byte; the
        # bytes before data_start are header and are simply not copied.
        offset = (plan_.data_start // ALIGN) * ALIGN
        preadv = os.preadv
        i = 0
        with torch.cuda.stream(stream):
            while offset < end_file:
                # `need` is the bytes we actually want; `room` is how far
                # O_DIRECT is allowed to write, which must be a whole number of
                # pages. A safetensors file ends exactly where its tensor data
                # does, so the LAST window is normally ragged: the kernel short
                # reads it at EOF, and the loop must stop on `need` rather than
                # on `room` -- another preadv would then start at an unaligned
                # offset past EOF, which is EINVAL on some filesystems rather
                # than the 0 one might expect.
                need = min(chunk, end_file - offset)
                room = min(chunk, ((need + ALIGN - 1) // ALIGN) * ALIGN)
                j = i % nbuf
                if armed[j]:
                    events[j].synchronize()  # this buffer is free to refill
                view = views[j]
                got = 0
                while got < need:
                    n = preadv(fd, [view[got:room]], offset + got)
                    if n == 0:
                        break
                    got += n
                if got == 0:
                    break
                got = min(got, need)  # padding past EOF is not ours to copy
                lo = max(plan_.data_start, offset)
                hi = offset + got
                if hi > lo:
                    slab[lo - plan_.data_start : hi - plan_.data_start].copy_(
                        bufs[j][lo - offset : hi - offset], non_blocking=True
                    )
                    events[j].record(stream)
                    armed[j] = True
                offset += got
                i += 1
        for j in range(nbuf):
            if armed[j]:
                events[j].synchronize()
        torch.cuda.synchronize(dev)
        if offset < end_file:
            raise ValueError(
                f"{plan_.path}: read stopped at {offset}, {end_file - offset} "
                f"bytes of declared tensor data were never read"
            )
    finally:
        os.close(fd)

    out = {}
    for name, dt, shape, beg, end in plan_.entries:
        out[name] = slab[beg:end].view(dt).view(shape)
    return out


def load(path, device="cuda", chunk_mib=64, nbuf=3, prefetch=None, direct=None):
    """Read a safetensors file onto ``device`` and return its state dict.

    Falls back, loudly in the returned report, when this route does not apply:
    a non-CUDA device, a file whose offsets cannot be viewed out of one slab,
    or a filesystem that refuses O_DIRECT (tmpfs and some network mounts do).
    """
    torch = _torch()
    report = {"route": "slab", "path": str(path)}
    plan_ = plan(path)
    report["tensors"] = len(plan_)
    report["bytes"] = plan_.nbytes

    bad = _aligned_for_views(plan_)
    if torch.device(device).type != "cuda" or bad:
        from safetensors.torch import load_file

        report["route"] = "safetensors_load_file"
        report["reason"] = bad or f"device {device} is not cuda"
        t0 = time.perf_counter()
        sd = load_file(os.fspath(path), device=str(device))
        report["seconds"] = time.perf_counter() - t0
        return sd, report

    if prefetch is None:
        prefetch = SlabPrefetch(plan_.nbytes, device, chunk_mib, nbuf)
    elif prefetch.nbytes != plan_.nbytes:
        raise ValueError(
            f"prefetched slab is {prefetch.nbytes} bytes, this file needs "
            f"{plan_.nbytes}"
        )
    slab, bufs = prefetch.wait()
    report["slab_seconds"] = round(prefetch.seconds, 3)

    attempts = (True, False) if direct is None else (bool(direct),)
    last = None
    for use_direct in attempts:
        try:
            t0 = time.perf_counter()
            sd = read_into(plan_, slab, bufs, device, direct=use_direct)
            report["seconds"] = round(time.perf_counter() - t0, 3)
            report["direct"] = use_direct
            report["gbps"] = round(plan_.nbytes / 1e9 / max(report["seconds"], 1e-9), 2)
            if not use_direct:
                report["reason"] = f"O_DIRECT refused: {last}"
            return sd, report
        except OSError as exc:
            # EINVAL here means the filesystem does not do O_DIRECT. Anything
            # else is a real I/O failure and must not be retried quietly.
            if use_direct and exc.errno == _errno.EINVAL:
                last = f"errno {exc.errno} {exc.strerror}"
                continue
            raise
    raise OSError(f"could not read {path}: {last}")


def load_state_dict_from(path, model, device="cuda", prefetch=None, **kw):
    """Put ``path`` into ``model`` on ``device``, strictly, and finish the job.

    Three details here were each forced by a measurement, and all three are
    easy to get wrong silently:

    * ``assign=True`` is what makes this free -- the slab's tensors become the
      parameters rather than being copied into freshly allocated ones. It only
      works on a skeleton built under ``init_empty_weights()``.

    * ``_materialize_uninitialized`` only touches tensors that are on the meta
      device. ``accelerate.init_empty_weights()`` leaves BUFFERS on the real
      device by default, so a model's non-persistent buffers (ESM C has 80
      ``inv_freq``) are built by ``__init__``, are in no checkpoint, and are
      skipped here. Without the ``model.to(device)`` below the first forward
      dies with "found at least two devices". A load timer never sees this;
      only a real forward does.

    * Build the skeleton inside ``with torch.device(device):``. Those same
      buffers are computed with transcendentals, and computing them on the CPU
      instead of the card changes the low bits -- measured, on bitwise
      identical weights, as a 1.0% relative shift in every element of the
      pooled embedding (0.018140374 -> 0.018186355, cosine 0.999865). The
      weights were never the difference.
    """
    torch = _torch()
    sd, report = load(path, device=device, prefetch=prefetch, **kw)
    incompatible = model.load_state_dict(sd, strict=False, assign=True)
    report["missing_keys"] = list(incompatible.missing_keys)
    report["unexpected_keys"] = list(incompatible.unexpected_keys)
    if report["missing_keys"] or report["unexpected_keys"]:
        raise ValueError(
            f"{path} does not match this model: "
            f"{len(report['missing_keys'])} missing "
            f"{report['missing_keys'][:5]}, "
            f"{len(report['unexpected_keys'])} unexpected "
            f"{report['unexpected_keys'][:5]}"
        )
    if hasattr(model, "_materialize_uninitialized"):
        model._materialize_uninitialized(device=torch.device(device))
    model.to(torch.device(device))
    stray = [
        (n, str(t.device))
        for n, t in list(model.named_parameters()) + list(model.named_buffers())
        if t.device.type != torch.device(device).type
    ]
    if stray:
        raise ValueError(f"{len(stray)} tensors are not on {device}: {stray[:5]}")
    report["offdevice"] = 0
    return report


# -------------------------------------------------------------------- baking


def digest(path, chunk=1 << 22) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            b = fh.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def source_fingerprint(paths) -> list:
    """Size and mtime per source file -- the cheap check a start can afford.

    A start must not re-hash 24 GiB to decide whether a bake is stale, and it
    must not skip the question either. The bake records sha256 (it has read
    every byte anyway) and a start compares size and mtime; a mismatch sends
    it back to the stock path rather than loading weights that may be wrong.
    """
    out = []
    for p in sorted(os.fspath(x) for x in paths):
        st = os.stat(p)
        out.append(
            {
                "name": os.path.basename(p),
                "size": st.st_size,
                "mtime_ns": st.st_mtime_ns,
            }
        )
    return out


def hub_cache_root() -> Path:
    """Where THIS machine keeps its Hugging Face hub cache."""
    env = os.environ.get("HF_HUB_CACHE")
    if env:
        return Path(env).expanduser()
    home = os.environ.get("HF_HOME")
    if home:
        return Path(home).expanduser() / "hub"
    return Path.home() / ".cache" / "huggingface" / "hub"


def hub_reference(path):
    """``{"repo", "revision"}`` if ``path`` is a snapshot in a hub cache, else None.

    The alternative -- recording the absolute source directory -- has two faults
    that only show up later. It pins the bake to one machine, so the manifest
    cannot be checked anywhere else; and it writes the account name into a file
    that may well be copied or shared. A repo id and a revision are what the
    source actually IS. The path is only where this machine happens to keep it.
    """
    parts = Path(path).resolve().parts
    try:
        i = len(parts) - 1 - parts[::-1].index("snapshots")
    except ValueError:
        return None
    if i == 0 or i + 1 >= len(parts):
        return None
    folder = parts[i - 1]
    if not folder.startswith("models--"):
        return None
    return {
        "repo": folder[len("models--") :].replace("--", "/"),
        "revision": parts[i + 1],
    }


def hub_snapshot_dir(ref):
    """Resolve a :func:`hub_reference` against this machine's cache, or None."""
    if not isinstance(ref, dict):
        return None
    repo, revision = ref.get("repo"), ref.get("revision")
    if not repo or not revision:
        return None
    folder = "models--" + str(repo).replace("/", "--")
    found = hub_cache_root() / folder / "snapshots" / str(revision)
    return found if found.is_dir() else None


def redact_home(path) -> str:
    """A ``~``-relative string when the path is under $HOME, else unchanged."""
    target = Path(path)
    try:
        return "~/" + str(target.relative_to(Path.home()))
    except ValueError:
        return str(target)


def source_reference(path) -> dict:
    """What a manifest should record about where the sources came from.

    Both forms, because they answer different questions: the hub reference
    survives being moved to another machine, and the redacted path is the only
    thing available for a checkpoint that was never in a hub cache.
    """
    out = {"source_dir": redact_home(path)}
    ref = hub_reference(path)
    if ref is not None:
        out["source_hub"] = ref
    return out


def sources_match_by_digest(out_dir, sources):
    """(True | False | None, reason) -- the expensive staleness check.

    NOTHING AT START-UP MAY CALL THIS. It reads every source byte, which is the
    cost the cheap check in :func:`baked_state` exists to avoid.

    It is here for the bake. Re-downloading a checkpoint rewrites every mtime
    without changing a byte, and the cheap check cannot tell that from a real
    change -- measured on the reference host, where a re-fetch of an identical
    ESM C snapshot cost a needless 59.5 s bake and a 27.9 GiB memory peak. A
    step that is about to read every source byte anyway can afford to hash them
    first and find out. Returns None when the manifest kept no digests, which is
    not the same answer as False and must not be treated as one.
    """
    man = read_manifest(out_dir)
    if man is None:
        return None, f"no {MANIFEST} in {out_dir}"
    was = man.get("sha256_sources")
    if not was:
        return None, f"{MANIFEST} recorded no source digests"
    try:
        now = {Path(p).name: digest(p) for p in sources}
    except OSError as exc:
        return None, f"cannot read the source weights: {exc}"
    if was == now:
        return True, f"all {len(now)} source digest(s) match the bake"
    differing = sorted(k for k in set(was) | set(now) if was.get(k) != now.get(k))
    return False, f"source digest(s) differ: {', '.join(differing)}"


def refresh_fingerprint(out_dir, sources) -> list:
    """Rewrite the cheap size/mtime fingerprint, keeping everything else.

    Called only after :func:`sources_match_by_digest` has said the bytes are
    unchanged. Without it a re-download would make every later start pay the
    cheap check's false alarm and fall back to the stock loader, even though the
    digests proved the bake is good.
    """
    out_dir = Path(out_dir)
    man = read_manifest(out_dir)
    if man is None:
        raise FileNotFoundError(f"no {MANIFEST} in {out_dir}")
    man["sources"] = source_fingerprint(sources)
    path = out_dir / MANIFEST
    tmp = path.with_suffix(path.suffix + ".partial")
    tmp.write_text(json.dumps(man, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, path)
    return man["sources"]


#: Where a prepared checkpoint belongs. NOT under ``~/.cache``: that name tells
#: every other tool, and every person short of disk, that the directory is
#: disposable. This one is not cheaply disposable -- regenerating it needs the
#: sources still present (90 s) or a re-download (another 460 s), and a 28 GiB
#: host-memory peak that a smaller machine cannot reach at all.
DEFAULT_BAKE_ROOT = "~/model-weights/baked"

#: Where bakes used to go. Still read, so one made before the move keeps working.
LEGACY_BAKE_ROOT = "~/.cache/tooluniverse/baked"


def default_bake_dir(name):
    """The new home for a bake called ``name``, unless only the old one holds one.

    Both the provider that reads a bake and the tooling that writes one have to
    agree on this, and they live in different packages, so the rule is here
    rather than in either of them.
    """
    fresh = Path(DEFAULT_BAKE_ROOT).expanduser() / name
    if (fresh / MANIFEST).is_file():
        return fresh
    legacy = Path(LEGACY_BAKE_ROOT).expanduser() / name
    if (legacy / MANIFEST).is_file():
        return legacy
    return fresh


def bake(out_dir, tensors, sources, *, dtype=None, extra=None, keep_cache=False):
    """Write ``tensors`` as one safetensors file plus a manifest beside it.

    ``tensors`` is an iterable of ``(name, tensor)``. It is consumed lazily and
    each source tensor is dropped as soon as it has been cast, because the
    point of this step is not to hold the fp32 checkpoint and the bf16 copy at
    once -- the stock load's whole problem is that it does.
    """
    torch = _torch()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / WEIGHT_FILE
    tmp = out_dir / (WEIGHT_FILE + ".partial")

    cast = {}
    counts = {}
    t0 = time.perf_counter()
    for name, tensor in tensors:
        t = tensor
        if dtype is not None and t.is_floating_point() and t.dtype != dtype:
            t = t.to(dtype)
        t = t.detach().contiguous().cpu()
        cast[name] = t
        counts[str(t.dtype)] = (
            counts.get(str(t.dtype), 0) + t.numel() * t.element_size()
        )
        del tensor, t
    nbytes = sum(counts.values())

    from safetensors.torch import save_file

    save_file(cast, os.fspath(tmp))
    del cast
    os.replace(tmp, target)
    seconds = time.perf_counter() - t0

    manifest = {
        "format": 1,
        "weight_file": WEIGHT_FILE,
        "dtype": str(dtype) if dtype is not None else None,
        "tensors": len(plan(target)),
        "bytes": nbytes,
        "bytes_by_dtype": counts,
        "sha256": digest(target),
        # The whole file, header included -- what a start stats. `bytes` above
        # is the tensor payload only, which is not the same number.
        "file_bytes": target.stat().st_size,
        "sources": source_fingerprint(sources),
        "seconds": round(seconds, 2),
        "torch": torch.__version__,
    }
    if extra:
        manifest.update(extra)
    (out_dir / MANIFEST).write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    )

    if not keep_cache:
        # The bake just read the fp32 sources and wrote this file; leaving all
        # of it in the page cache is precisely what fragments the zone the next
        # start allocates from.
        for p in list(sources) + [target]:
            try:
                drop_page_cache(p)
            except OSError:
                pass
    return manifest


def read_manifest(out_dir):
    p = Path(out_dir) / MANIFEST
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def baked_state(out_dir, sources=None):
    """(path or None, reason). The reason is for a log line, always set.

    ``sources`` is the published checkpoint this was baked from. A WORKER
    should leave it None: resolving the source directory means importing the
    model package's hub resolver, and the whole point of checking early is to
    start the slab allocation BEFORE that import. The manifest records the
    directory it read and each file's size and mtime, so re-statting those same
    paths answers the only question a start has -- did the source change under
    us -- without importing anything. A moved or deleted source dir fails the
    stat and sends the start back to the stock path, which is the right answer.
    """
    out_dir = Path(out_dir)
    man = read_manifest(out_dir)
    if man is None:
        return None, f"no {MANIFEST} in {out_dir}"
    target = out_dir / man.get("weight_file", WEIGHT_FILE)
    if not target.is_file():
        return None, f"{MANIFEST} names {target.name}, which is not there"
    # The artifact's own size, which the manifest records and a start can check
    # for free. This catches the likely corruption -- a bake killed partway, or
    # a disk that filled -- without hashing 11.83 GiB at every start. A start
    # cannot afford the digest; it can afford a stat, and a truncated file that
    # got past this check would fail deep inside the read instead of here.
    want_bytes = man.get("file_bytes")
    if want_bytes is not None:
        have = target.stat().st_size
        if have != want_bytes:
            return None, (
                f"{target.name} is {have} bytes, the manifest recorded "
                f"{want_bytes} — it is truncated or was replaced; re-run the "
                f"prepare step"
            )
    was = man.get("sources") or []
    # The hub reference first: it is the only form that still resolves after the
    # bake is copied to another machine, where the recorded absolute path means
    # nothing. The redacted path is the fallback for a checkpoint that never
    # lived in a hub cache.
    pinned = hub_snapshot_dir(man.get("source_hub"))
    if sources is None:
        root = pinned
        if root is None:
            recorded = man.get("source_dir")
            if not recorded:
                return None, f"{MANIFEST} records no source to re-check"
            root = Path(recorded).expanduser()
        sources = [root / e["name"] for e in was]
    # WHEN THE SOURCE IS PINNED TO A REVISION, mtime carries no information and
    # must not be allowed to speak. A hub snapshot directory is named after the
    # commit it is, so `snapshots/<sha>` either holds those bytes or does not
    # exist; re-fetching the same revision rewrites every mtime and changes
    # nothing else.
    #
    # Leaving mtime in made the fallback STICKY, which is worse than slow: one
    # stock start calls the model package's resolver, the resolver re-fetches,
    # every mtime moves, and from then on EVERY start re-reads the cheap check,
    # calls the bake stale and takes the 150 s path -- until somebody happens to
    # re-run the prepare step. Measured here, exactly that way round.
    by_revision = pinned is not None and all(Path(f).parent == pinned for f in sources)
    try:
        now = source_fingerprint(sources)
    except OSError as exc:
        return None, f"cannot stat the source weights: {exc}"
    if by_revision:
        was = [{"name": e["name"], "size": e["size"]} for e in was]
        now = [{"name": e["name"], "size": e["size"]} for e in now]
    if was != now:
        # Size and mtime, so this cannot tell a changed checkpoint from one that
        # was merely re-downloaded. Say which it looks like, because the two want
        # different actions and `sources_match_by_digest` can settle it for a
        # caller that can afford to read the bytes.
        sized = {e["name"]: e["size"] for e in was}
        resized = sorted(e["name"] for e in now if sized.get(e["name"]) != e["size"])
        detail = (
            f"size changed for {', '.join(resized)}"
            if resized
            else "same sizes, different mtimes -- a re-download looks like this"
        )
        if by_revision:
            # mtime was already excluded above, so reaching here means the
            # revision's own files are not what was baked from.
            detail = f"{detail}, under the pinned revision"
        return None, (
            f"the source weights changed since the bake ({detail}); re-run the "
            f"prepare step"
        )
    return target, (
        f"baked {man.get('dtype')} {man.get('bytes', 0) / 2**30:.2f} GiB, "
        f"{man.get('tensors')} tensors, from {len(was)} source file(s)"
    )
