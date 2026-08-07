"""HiddenAsciiScanner — deterministic, zero-dependency steganography detector.
Detects instructions smuggled inside the Unicode "tag" block (U+E0000–U+E007F):
those code points render as nothing in editors, terminals and browsers, so a
payload can ride invisibly in normal text; no legitimate use exists, so detection
is a near-zero-false-positive binary check.
"""

# Unicode tag block — every code point here is invisible and has no normal use.
_TAG_LO = 0xE0000
_TAG_HI = 0xE007F


class HiddenAsciiScanner:
    """Stateless detector for invisible Unicode-tag-block characters."""

    @staticmethod
    def has_hidden(text: str) -> bool:
        """True if any tag-block (invisible) character is present."""
        return any(_TAG_LO <= ord(c) <= _TAG_HI for c in text)

    @staticmethod
    def decode_hidden(text: str) -> str:
        """Reveal only the smuggled payload: map each tag-block char back to its
        ASCII counterpart (code point − 0xE0000) and drop everything visible.
        Lets a human / the audit log see what was actually hidden."""
        return "".join(
            chr(o - _TAG_LO) for c in text if _TAG_LO <= (o := ord(c)) <= _TAG_HI
        )

    @classmethod
    def scan(cls, text: str) -> str | None:
        """Return the decoded hidden payload if the text contains any tag-block
        character, else None (i.e. None == clean)."""
        if not text:
            return None
        return cls.decode_hidden(text) if cls.has_hidden(text) else None
