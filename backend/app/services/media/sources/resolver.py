import re
from urllib.parse import parse_qs, urlsplit

from backend.app.services.media.sources.exceptions import VideoURLValidationError
from backend.app.services.media.sources.schemas import ResolvedVideoURL
from backend.app.services.media.sources.security import parse_https_url

FACEBOOK_HOSTS = frozenset({"facebook.com", "www.facebook.com", "m.facebook.com"})
INSTAGRAM_HOSTS = frozenset({"instagram.com", "www.instagram.com"})
TIKTOK_HOSTS = frozenset({"tiktok.com", "www.tiktok.com", "m.tiktok.com"})


class VideoURLResolver:
    def __init__(self, *, direct_hosts: frozenset[str] = frozenset()) -> None:
        self.direct_hosts = direct_hosts

    def resolve(self, url: str, *, ads_media: bool = False) -> ResolvedVideoURL:
        wire_url, host = parse_https_url(url)
        parts = urlsplit(wire_url)
        if ads_media:
            return ResolvedVideoURL(
                "ads_api", "ad_video", None, f"https://{host}/[media]", wire_url
            )
        if host in FACEBOOK_HOSTS:
            reel = re.fullmatch(r"/reels?/([0-9]{1,64})/?", parts.path)
            video = re.fullmatch(
                r"/[A-Za-z0-9._-]{1,100}/videos/([0-9]{1,64})/?", parts.path
            )
            try:
                query = parse_qs(parts.query, max_num_fields=100)
            except ValueError:
                raise VideoURLValidationError() from None
            if reel:
                video_id = reel[1]
                normalized = f"https://www.facebook.com/reel/{video_id}/"
                return ResolvedVideoURL(
                    "facebook", "reel", video_id, normalized, normalized
                )
            if video or (
                parts.path in {"/watch", "/watch/"} and len(query.get("v", [])) == 1
            ):
                video_id = video[1] if video else query["v"][0]
                if re.fullmatch(r"[0-9]{1,64}", video_id):
                    normalized = f"https://www.facebook.com/watch/?v={video_id}"
                    return ResolvedVideoURL(
                        "facebook", "video", video_id, normalized, normalized
                    )
            raise VideoURLValidationError()
        if host in INSTAGRAM_HOSTS:
            match = re.fullmatch(r"/reels?/([A-Za-z0-9_-]{1,64})/?", parts.path)
            if match:
                normalized = f"https://www.instagram.com/reel/{match[1]}/"
                return ResolvedVideoURL(
                    "instagram", "reel", match[1], normalized, normalized
                )
            raise VideoURLValidationError()
        if host in TIKTOK_HOSTS:
            match = re.fullmatch(
                r"/@([A-Za-z0-9._]{1,32})/video/([0-9]{1,64})/?", parts.path
            )
            if match:
                normalized = f"https://www.tiktok.com/@{match[1]}/video/{match[2]}"
                return ResolvedVideoURL(
                    "tiktok", "video", match[2], normalized, normalized
                )
            raise VideoURLValidationError()
        if host not in self.direct_hosts:
            raise VideoURLValidationError()
        # Preserve signed query/path bytes for fetching; redact both in public output.
        return ResolvedVideoURL(
            "direct", "direct_video", None, f"https://{host}/[media]", wire_url
        )
