"""What pydexomizer makes of each file, as one digest per decrunch method.

``python tools/corpus.py FILE... --json OUT``: a PSID/RSID is taken as the PRG of its
load address and data, any other file as a PRG. Each is decrunched as sfx (entry from
its SYS line, then at its load address) and as mem (direction auto-detected), or by
``--methods``; OUT maps ``file -> {method: digest or error}`` (with ``--ok-only`` just
the files some method decrunched), so two installs' OUTs compare file by file.
"""

import argparse
import hashlib
import json
import pathlib

from pypsid import SidFile, SidFormatError
from tqdm import tqdm

from pydexomizer import decrunch_mem_auto, decrunch_sfx

SFX_MAX_STEPS = 2_000_000


def prg_of(data):
    """``data`` as a PRG: a SID's load address and image, else the bytes themselves."""
    if data[:4] not in (b"PSID", b"RSID"):
        return data
    sid = SidFile.parse(data)
    return sid.load_address.to_bytes(2, "little") + sid.image


def digest(result):
    """``start:entry:cycles:sha256(data)`` of an SfxResult, ``start:sha256`` of a mem one."""
    data = bytes(result.data)
    head = [str(result.start)]
    if hasattr(result, "cycles"):
        head += [str(result.entry), str(result.cycles)]
    return ":".join(head + [hashlib.sha256(data).hexdigest()[:16], str(len(data))])


METHODS = ("sfx", "sfx@load", "mem")


def outcomes(prg, methods=METHODS):
    """``{method: digest or "TypeName: message"}`` for each of ``methods`` on ``prg``."""
    load = prg[0] | (prg[1] << 8)
    calls = {
        "sfx": lambda: decrunch_sfx(prg, max_steps=SFX_MAX_STEPS),
        "sfx@load": lambda: decrunch_sfx(prg, entry=load, max_steps=SFX_MAX_STEPS),
        "mem": lambda: decrunch_mem_auto(prg),
    }
    out = {}
    for name in methods:
        call = calls[name]
        try:
            out[name] = digest(call())
        except Exception as exc:  # pylint: disable=broad-exception-caught
            out[name] = f"{type(exc).__name__}: {exc}"
    return out


def main(argv=None):
    """Write each file's outcomes as JSON."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="+", type=pathlib.Path)
    ap.add_argument("--json", type=pathlib.Path, required=True)
    ap.add_argument("--methods", default=",".join(METHODS), help=f"of {METHODS}")
    ap.add_argument(
        "--ok-only", action="store_true", help="keep files some method decrunched"
    )
    args = ap.parse_args(argv)
    result = {}
    for path in tqdm(args.files, unit="file"):
        try:
            got = outcomes(prg_of(path.read_bytes()), args.methods.split(","))
        except SidFormatError as exc:
            got = {"sid": f"SidFormatError: {exc}"}
        if not args.ok_only or any(v[0].isdigit() for v in got.values()):
            result[str(path)] = got
    args.json.write_text(json.dumps(result, indent=1, sort_keys=True), encoding="utf-8")


if __name__ == "__main__":
    main()
