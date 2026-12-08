class Epub2Mp3Error(Exception):
    """Base error for user-facing conversion failures."""


class ConfigError(Epub2Mp3Error):
    """Invalid application configuration."""


class EpubError(Epub2Mp3Error):
    """Unreadable or unsafe EPUB input."""


class ReviewError(Epub2Mp3Error):
    """Review, selection, or approval state is invalid."""


class ApprovalRequired(ReviewError):
    """Selected text has not been approved or changed after approval."""


class SynthesisError(Epub2Mp3Error):
    """Text-to-speech synthesis failed."""


class AudioError(Epub2Mp3Error):
    """Audio conversion, assembly, or encoding failed."""


class CancelledError(Epub2Mp3Error):
    """The user cancelled the conversion."""
