class MatchingInputError(ValueError):
    """Sanitized caller error; no source payloads, URLs or media in the message."""

    def __init__(self) -> None:
        super().__init__("Matching input exceeds limits or has inconsistent evidence")
