"""The error of a step of the pipeline, raised by the steps and the rules they share.

A step raises :class:`PipelineError` when it cannot run or does not finish
its work, with words that say why. ``cli._run_step`` ends the command with
those words, as one line that begins ``Error:``.
"""


class PipelineError(RuntimeError):
    """Raised when a step cannot run or does not finish its work."""
