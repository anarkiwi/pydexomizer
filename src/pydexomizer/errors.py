"""What pydexomizer raises for bytes that are not the exomizer data asked for."""


class NotExomizerError(Exception):
    """The input does not decrunch as the exomizer format it was given as."""


class DecodeError(NotExomizerError, ValueError):
    """A raw, mem or level stream that does not decode."""


class SfxError(NotExomizerError, RuntimeError):
    """An sfx stub that jams, or does not decrunch within its step bound."""
