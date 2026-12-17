"""Application-level errors that frontends may handle explicitly."""


class FlashFreeCaptureUnavailable(RuntimeError):
    """The selected platform could not capture a frame without a screen flash."""


class DescriptionGenerationError(RuntimeError):
    """A screenshot was captured, but its activity description could not be generated."""
