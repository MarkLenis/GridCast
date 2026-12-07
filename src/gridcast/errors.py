"""Named failures. Fallback logic catches these and nothing broader."""


class GridcastError(Exception):
    """Base class for expected, handled failures."""


class SourceUnavailableError(GridcastError):
    """An external source could not be reached or returned an error."""


class ContractViolationError(GridcastError):
    """Data does not satisfy the forecast contract."""


class DataValidationError(GridcastError):
    """A data slice failed validation and was not stored."""


class MissingDataError(GridcastError):
    """Data needed for a step is not in the database."""
