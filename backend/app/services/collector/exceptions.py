from backend.app.core.exceptions import (
    ConfigurationError,
    PermissionDeniedError,
    ProviderTimeoutError,
    ToolNetError,
    ValidationError,
)


class CollectorError(ToolNetError):
    code = "COLLECTOR_ERROR"
    status_code = 500
    message = "ADS collector operation failed"


class CollectorDisabledError(ConfigurationError):
    code = "COLLECTOR_DISABLED"
    message = "ADS collector is disabled"


class DuplicateCollectorJobError(ToolNetError):
    code = "COLLECTOR_DUPLICATE_JOB"
    status_code = 409
    message = "A collector job with this idempotency key already exists"


class SourceStorageDeniedError(PermissionDeniedError):
    code = "SOURCE_STORAGE_DENIED"

    def __init__(self, reason: str = "denied") -> None:
        self.reason = reason
        if reason == "temporary_cache_only":
            self.message = (
                "Source allows temporary caching only; durable storage is denied"
            )
        elif reason == "country_out_of_scope":
            self.message = "Requested country is outside the permitted source scope"
        else:
            self.message = "Source data storage is not permitted by policy"
        super().__init__()


class CollectorInputError(ValidationError):
    code = "COLLECTOR_INVALID_INPUT"
    message = "Collector input or batch configuration is invalid"


class InvalidAdvertisementError(ValidationError):
    code = "INVALID_ADVERTISEMENT"
    message = "Advertisement batch contains no valid records"


class CollectorTimeoutError(ProviderTimeoutError):
    code = "COLLECTOR_TIMEOUT"
    message = "ADS collector job timed out"
    retryable = False


class SyncDisabledError(ConfigurationError):
    code = "ADS_SYNC_DISABLED"
    message = "ADS synchronization is disabled"


class SyncDeadlineExceededError(ProviderTimeoutError):
    code = "ADS_SYNC_DEADLINE_EXCEEDED"
    message = "ADS synchronization job exceeded its deadline"
    retryable = False


class RetentionDisabledError(ConfigurationError):
    code = "ADS_RETENTION_CLEANUP_DISABLED"
    message = "ADS retention cleanup deletion is disabled"


class JobLeaseLostError(ToolNetError):
    code = "COLLECTOR_JOB_LEASE_LOST"
    status_code = 409
    message = "Collector job lease expired or was claimed by another worker"
