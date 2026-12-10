"""The error of a step of the pipeline, raised by the steps and the rules they share.

A step raises :class:`PipelineError` when it cannot run or does not finish
its work, with words that say why. ``cli._run_step`` prints ``Error:`` and
those words, redacted, on standard error, and ends the command with status
1.
"""


class PipelineError(RuntimeError):
    """Raised when a step cannot run or does not finish its work."""
