from backend.app.core.exceptions import MediaProcessingError


class VideoSourceError(MediaProcessingError):
    """Public messages must never contain URLs, headers, paths or provider bodies."""

    code = "VIDEO_SOURCE_ERROR"
    message = "Video source could not be processed"


class VideoURLDisabledError(VideoSourceError):
    code = "VIDEO_URL_DISABLED"
    status_code = 503
    message = "Video URL processing or this source is disabled"


class VideoSourceContractError(VideoSourceError):
    code = "VIDEO_SOURCE_CONTRACT_REQUIRED"
    status_code = 503
    message = "A verified source contract and access permission are required"


class VideoURLValidationError(VideoSourceError):
    code = "VIDEO_URL_INVALID"
    message = "A supported HTTPS video URL is required"


class VideoSourceSecurityError(VideoSourceError):
    code = "VIDEO_SOURCE_SECURITY_REJECTED"
    status_code = 403
    message = "Video source violates the authorized host or public network policy"


class VideoDownloadError(VideoSourceError):
    code = "VIDEO_DOWNLOAD_FAILED"
    status_code = 502
    message = "Authorized video download failed"


class VideoDownloadTimeoutError(VideoDownloadError):
    code = "VIDEO_DOWNLOAD_TIMEOUT"
    status_code = 504
    message = "Video download exceeded its deadline"


class VideoDownloadTooLargeError(VideoSourceError):
    code = "VIDEO_DOWNLOAD_TOO_LARGE"
    status_code = 413
    message = "Video download exceeds the configured byte limit"


class VideoDownloadFormatError(VideoSourceError):
    code = "VIDEO_DOWNLOAD_INVALID_FORMAT"
    status_code = 415
    message = "Downloaded media must be an allowed MP4, MOV or WebM video"


class VideoDownloadRedirectError(VideoDownloadError):
    code = "VIDEO_DOWNLOAD_REDIRECT_REJECTED"
    message = "Video redirect is invalid or exceeds the redirect limit"
