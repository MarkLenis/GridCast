"""Named failures. Fallback logic catches these and nothing broader."""


class GridcastError(Exception):
    """Base class for expected, handled failures."""


class SourceUnavailableError(GridcastError):
    """An external source could not be reached or returned an error."""


class ContractViolationError(GridcastError):
    """Data does not satisfy the forecast contract."""


class InsufficientDataError(GridcastError):
    """Not enough history to train, backtest or forecast."""
