import math
from io import BytesIO

from PIL import Image, ImageFilter, ImageStat

from backend.app.services.media.fingerprint import is_similar, perceptual_hash
from backend.app.services.media.schemas import FrameQuality, VideoFrame
from backend.app.services.vision.schemas import PreparedImage


def _sharpness(gray: Image.Image) -> float:
    if min(gray.size) < 3:
        return 0.0
    with (
        gray.filter(
            ImageFilter.Kernel(
                (3, 3),
                (0, -1, 0, -1, 4, -1, 0, -1, 0),
                scale=1,
                offset=128,
            )
        ) as edges,
        edges.crop((1, 1, edges.width - 1, edges.height - 1)) as interior,
    ):
        return float(ImageStat.Stat(interior).var[0])


def assess_frame(image: PreparedImage, timestamp: float) -> VideoFrame:
    """Cheap visual heuristics; detail coverage is not semantic occlusion detection."""
    with Image.open(BytesIO(image.data)) as source:
        fingerprint = perceptual_hash(source)
        with source.convert("L") as gray:
            gray.thumbnail((256, 256), Image.Resampling.LANCZOS)
            histogram = gray.histogram()
            count = gray.width * gray.height
            brightness = ImageStat.Stat(gray).mean[0] / 255
            dark = sum(histogram[:24]) / count
            clipped = sum(histogram[245:]) / count
            # A discrete Laplacian measures high-frequency detail after a common resize.
            sharpness = _sharpness(gray)
            detailed = 0
            for row in range(4):
                for column in range(4):
                    box = (
                        column * gray.width // 4,
                        row * gray.height // 4,
                        (column + 1) * gray.width // 4,
                        (row + 1) * gray.height // 4,
                    )
                    if box[0] == box[2] or box[1] == box[3]:
                        continue
                    with gray.crop(box) as tile:
                        detailed += ImageStat.Stat(tile).stddev[0] >= 8
    coverage = detailed / 16
    exposure = max(0.0, 1 - abs(brightness - 0.5) * 2)
    detail = min(1.0, math.log1p(sharpness) / math.log1p(1000))
    score = max(
        0.0,
        min(
            1.0,
            0.55 * detail + 0.25 * exposure + 0.2 * coverage - 0.15 * clipped,
        ),
    )
    return VideoFrame(
        timestamp_seconds=timestamp,
        width=image.width,
        height=image.height,
        sha256=image.sha256,
        perceptual_hash=fingerprint,
        image=image,
        quality=FrameQuality(
            brightness=brightness,
            dark_fraction=dark,
            clipped_fraction=clipped,
            sharpness=sharpness,
            detail_coverage=coverage,
            score=score,
        ),
    )


def select_frames(candidates: list[VideoFrame], maximum: int) -> tuple[VideoFrame, ...]:
    if maximum < 1:
        return ()
    maximum = min(maximum, 4)
    selected: list[VideoFrame] = []
    for frame in sorted(
        candidates, key=lambda item: (-item.quality.score, item.timestamp_seconds)
    ):
        quality = frame.quality
        if quality.dark_fraction > 0.9 or quality.brightness < 0.06:
            continue
        if quality.sharpness < 12 or quality.detail_coverage < 0.125:
            continue
        if any(
            is_similar(frame.perceptual_hash, other.perceptual_hash)
            for other in selected
        ):
            continue
        selected.append(frame)
        if len(selected) >= maximum:
            break
    return tuple(sorted(selected, key=lambda item: item.timestamp_seconds))
