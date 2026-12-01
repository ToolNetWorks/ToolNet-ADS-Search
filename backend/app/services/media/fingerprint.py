from PIL import Image


def perceptual_hash(image: Image.Image) -> str:
    """64-bit horizontal difference hash (dHash), independent of JPEG bytes."""
    with (
        image.convert("L") as gray,
        gray.resize((9, 8), Image.Resampling.LANCZOS) as small,
    ):
        pixels = small.tobytes()
    fingerprint = 0
    for row in range(8):
        for column in range(8):
            offset = row * 9 + column
            fingerprint = (fingerprint << 1) | (pixels[offset] > pixels[offset + 1])
    return f"{fingerprint:016x}"


def hamming_distance(first: str, second: str) -> int:
    return (int(first, 16) ^ int(second, 16)).bit_count()


def is_similar(first: str, second: str, *, maximum_distance: int = 6) -> bool:
    return hamming_distance(first, second) <= maximum_distance
