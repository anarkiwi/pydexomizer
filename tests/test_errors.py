"""Robustness: malformed input must raise ValueError, never crash."""

import pytest

from pydexomizer import DecodeError, SfxError, decrunch_raw, decrunch_sfx
from pydexomizer.rawdec import _ERR_MSG


def test_empty_input():
    with pytest.raises(ValueError):
        decrunch_raw(b"")


@pytest.mark.parametrize(
    "blob",
    [
        b"\x00",
        b"\x00\x01",
        b"\x01\x02\x03",
        b"\xff" * 8,
        bytes(range(16)),
    ],
)
def test_truncated_or_garbage_does_not_crash(blob):
    # Whatever the bytes, we must get a clean exception, not a segfault/hang.
    with pytest.raises(DecodeError):
        decrunch_raw(blob)


def test_error_messages_defined():
    assert set(_ERR_MSG) == {1, 2, 3}
    for msg in _ERR_MSG.values():
        assert isinstance(msg, str) and msg


LOW_LOOP = b"\x4c\x00\x03"  # at $0300: JMP $0300
PUSH_THEN_LOW = LOW_LOOP + bytes(0x100 - len(LOW_LOOP)) + b"\x48\x4c\x00\x03"


@pytest.mark.parametrize(
    "load,entry,code,message",
    [
        (0x1000, 0x1000, b"\x02", "sfx setup jammed"),
        (0x1000, 0x1000, b"\x4c\x00\x10", "sfx setup did not converge"),
        (0x0300, 0x0400, PUSH_THEN_LOW, "sfx setup did not converge"),
        (0x0300, 0x0300, LOW_LOOP, "sfx decrunch did not converge"),
    ],
)
def test_sfx_stub_that_never_decrunches_raises(load, entry, code, message):
    prg = bytes((load & 0xFF, load >> 8)) + code
    with pytest.raises(SfxError, match=message):
        decrunch_sfx(prg, entry=entry, max_steps=1000)
