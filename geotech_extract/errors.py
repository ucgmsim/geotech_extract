"""The error of a step of the pipeline, raised by the steps and the rules they share."""


class PipelineError(RuntimeError):
    """Raised when a step cannot run or does not finish its work."""
