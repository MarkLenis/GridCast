"""Named failures. Fallback logic catches these and nothing broader."""


class GridcastError(Exception):
    """Base class for expected, handled failures."""


class SourceUnavailableError(GridcastError):
    """An external source could not be reached or returned an error."""


class ContractViolationError(GridcastError):
    """Data does not satisfy the forecast contract."""


class InsufficientDataError(GridcastError):
    """Not enough history to train, backtest or forecast."""


class DataValidationError(GridcastError):
    """A data slice failed validation and was not stored."""


class StoreUnavailableError(GridcastError):
    """The database could not be reached; the API serves from its cache or answers 503."""
