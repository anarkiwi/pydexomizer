"""Self-extracting (sfx) PRG decompression.

Replicates ``decrunch_sfx`` from src/desfx.c of the reference exomizer by
running the 6502 sfx stub on jennings' native 6510 core and tracing the writes it
makes, then returning the largest contiguous written region as the output.
"""

from collections import namedtuple

import numpy as np
from jennings.devices.mpu6502 import MPU, Breakpoints
from jennings.memory import NativeMemory

from .basic import find_sys
from .errors import SfxError

SfxResult = namedtuple("SfxResult", ["start", "data", "entry", "cycles"])


class _C64Memory:
    """The C64's RAM with IO-bank write suppression and write tracing.

    Mirrors mem_access_write/read from src/desfx.c: when the IO area is banked
    in and visible, writes to $D000-$DFFF are dropped (they would hit IO, not
    RAM). Writes are recorded when tracing is enabled.
    """

    def __init__(self):
        self.ram = bytearray(65536)
        self.trace = False
        self.written = bytearray(65536)
        self.native = None

    def __len__(self):
        return 65536

    def __getitem__(self, addr):
        if isinstance(addr, slice):
            return self.ram[addr]
        return self.ram[addr]

    def __setitem__(self, addr, value):
        self.ram[addr] = self.store(addr, value)

    def store(self, addr, value):
        """The byte a CPU write of ``value`` to ``addr`` leaves in RAM, traced."""
        ram = self.ram
        b1 = ram[1]
        if (b1 & 4) == 4 and (b1 & 3) != 0 and 0xD000 <= addr < 0xE000:
            return ram[addr]
        if self.trace:
            self.written[addr] = 1
        return value & 0xFF

    def cpu(self):
        """jennings' native MPU on this RAM, its writes to the IO page going through
        :meth:`store`; :meth:`start_trace` routes the rest there too."""
        self.native = NativeMemory(self.ram, share=True)
        self.native.subscribe_to_write(range(0xD000, 0xE000), self.store)
        return MPU(memory=self.native)

    def start_trace(self):
        """Record every write from now on, the native CPU's included."""
        self.trace = True
        if self.native is not None:
            for span in (range(0xD000), range(0xE000, 0x10000)):
                self.native.subscribe_to_write(span, self.store)


def _largest_written_region(written):
    best_start = best_end = 0
    best_len = -1
    i = 0
    n = len(written)
    while i < n:
        if written[i]:
            j = i
            while j < n and written[j]:
                j += 1
            if j - i > best_len:
                best_len = j - i
                best_start = i
                best_end = j
            i = j
        else:
            i += 1
    return best_start, best_end


def _entry_point(ram, load_addr, entry):
    if entry is not None:
        return entry
    run, _ = find_sys(memoryview(ram)[load_addr:])
    if run != -1:
        return run
    return load_addr


def _run(cpu, until, max_steps, phase):
    """Run ``cpu`` natively until its PC is in the half-open ``until``; SfxError
    once it has executed more than ``max_steps`` instructions or jammed."""
    while not until[0] <= cpu.pc < until[1]:
        left = max_steps - cpu.steps
        if left < 0:
            raise SfxError(f"sfx {phase} did not converge")
        reason = cpu.run_until(
            max_cycles=2 * left + 2, breaks=Breakpoints(ranges=[until])
        )
        if reason == "jam":
            raise SfxError(f"sfx {phase} jammed at ${cpu.pc:04x}")


def _settle(cpu, max_steps, chunk=1 << 16):
    """From low memory, run ``cpu`` to the first instruction at which it is in low memory
    with ``SP == $F6``, or to the first that leaves low memory; SfxError past
    ``max_steps`` instructions or at a jam."""
    while cpu.pc < 0x0400 and cpu.sp != 0xF6:
        left = max_steps - cpu.steps
        if left <= 0:
            raise SfxError("sfx setup did not converge")
        state = cpu.save_state(ram=True)
        reason, rows = cpu.run_until(
            max_cycles=min(2 * left + 2, chunk),
            breaks=Breakpoints(ranges=[(0x0400, 0x10000)]),
            regs=True,
        )
        pc = np.asarray(rows.pc)
        sp = np.asarray(rows.sp)
        hit = np.flatnonzero((pc[1:] < 0x0400) & (sp[:-1] == 0xF6))
        if hit.size:
            cycles = np.asarray(rows.cycles)
            cpu.load_state(state)
            cpu.run_until(max_cycles=int(cycles[hit[0] + 1] - cycles[0]) - 1)
            return
        if reason == "jam":
            raise SfxError(f"sfx setup jammed at ${cpu.pc:04x}")


def decrunch_sfx(prg, entry=None, max_steps=8_000_000):
    """Decompress a self-extracting exomizer PRG.

    Runs the 6502 sfx stub on an emulated CPU (the same approach as the
    reference ``exomizer desfx`` command) and returns the largest contiguous
    region written during decrunching.

    Args:
        prg: the .prg bytes (2-byte load address followed by the payload).
        entry: address at which to start executing the stub (i.e. the SYS
            target), auto-detected from the BASIC SYS line if None. This is the
            stub entry, not the decrunched program's entry.
        max_steps: safety bound on emulated instructions; a wrong entry that
            never converges raises SfxError instead of looping forever.

    Returns:
        SfxResult(start, data, entry, cycles). ``entry`` is where the stub
        jumped after decrunching (the decrunched program's entry point).
    """
    load_addr = prg[0] | (prg[1] << 8)
    mem = _C64Memory()
    body = prg[2:]
    mem.ram[load_addr : load_addr + len(body)] = body
    mem.ram[1] = 0x37

    run = _entry_point(mem.ram, load_addr, entry)

    cpu = mem.cpu()
    cpu.pc = run
    cpu.sp = 0xF6
    cpu.p = 0

    # setup phase: run until control drops into low memory with a clean stack
    _run(cpu, (0x0000, 0x0400), max_steps, "setup")
    while cpu.sp != 0xF6:
        _settle(cpu, max_steps)
        _run(cpu, (0x0000, 0x0400), max_steps, "setup")

    # decrunch phase: runs in low memory until it jumps to the decrunched code; it is
    # traced only once an untraced run has shown that it gets there
    state, steps = cpu.save_state(ram=True), cpu.steps
    _run(cpu, (0x0400, 0x10000), max_steps, "decrunch")
    cpu.load_state(state)
    mem.start_trace()
    _run(cpu, (0x0400, 0x10000), max_steps + cpu.steps - steps, "decrunch")

    start, end = _largest_written_region(mem.written)
    data = bytes(mem.ram[start:end])
    return SfxResult(start, data, cpu.pc, cpu.processorCycles)
