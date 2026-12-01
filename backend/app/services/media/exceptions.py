from backend.app.core.exceptions import MediaProcessingError


class VideoProcessingError(MediaProcessingError):
    """Public errors omit source paths, media bytes and subprocess diagnostics."""

    code = "VIDEO_PROCESSING_ERROR"
    message = "Video processing failed"


class VideoValidationError(VideoProcessingError):
    code = "VIDEO_VALIDATION_ERROR"
    message = "A valid local video file is required"


class VideoTooLargeError(VideoValidationError):
    code = "VIDEO_TOO_LARGE"
    status_code = 413
    message = "Video exceeds the configured byte limit"


class VideoTooLongError(VideoValidationError):
    code = "VIDEO_TOO_LONG"
    message = "Video exceeds the configured duration limit"


class VideoUnsupportedFormatError(VideoValidationError):
    code = "VIDEO_UNSUPPORTED_FORMAT"
    status_code = 415
    message = "Only MP4, MOV and WebM video containers are supported"


class VideoInvalidStreamError(VideoValidationError):
    code = "VIDEO_INVALID_STREAM"
    message = "Video is corrupt or has no usable video stream"


class VideoNoUsableFramesError(VideoValidationError):
    code = "VIDEO_NO_USABLE_FRAMES"
    message = "Video has no usable frames for product recognition"


class VideoDependencyError(VideoProcessingError):
    code = "VIDEO_DEPENDENCY_UNAVAILABLE"
    status_code = 503
    message = "FFmpeg or FFprobe executable is unavailable"


class VideoTimeoutError(VideoProcessingError):
    code = "VIDEO_TIMEOUT"
    status_code = 504
    message = "Video processing exceeded the job deadline"


class VideoOutputLimitError(VideoProcessingError):
    code = "VIDEO_OUTPUT_LIMIT"
    message = "Video processing output exceeded the resource limit"
