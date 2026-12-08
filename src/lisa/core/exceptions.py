class LisaError(Exception):
    """Base exception for Lisa."""


class ConfigurationError(LisaError):
    """Raised when application configuration is invalid."""