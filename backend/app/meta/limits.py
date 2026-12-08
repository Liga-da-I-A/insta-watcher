"""Meta platform limits, in one place. Changing any of these needs a conversation first."""

from datetime import timedelta

# Private replies per hour per professional account (posts and reels).
PRIVATE_REPLY_HOURLY_LIMIT = 750
RATE_WINDOW = timedelta(hours=1)

# A private reply must go out within 7 days of the comment.
PRIVATE_REPLY_MAX_COMMENT_AGE = timedelta(days=7)

# Messaging window opened by a user message (phase 3).
MESSAGING_WINDOW = timedelta(hours=24)

# Button template.
BUTTON_TITLE_MAX_CHARS = 20
MAX_BUTTONS = 3

# Text message size accepted by the Send API.
MESSAGE_TEXT_MAX_CHARS = 1000

# Retry after a confirmed, retryable rejection (rate limits). One initial try plus these.
RETRY_BACKOFF = (timedelta(minutes=5), timedelta(minutes=15), timedelta(minutes=45))
MAX_ATTEMPTS = 1 + len(RETRY_BACKOFF)

# Long-lived Instagram tokens: refresh needs a token at least 24 hours old.
TOKEN_MIN_AGE_FOR_REFRESH = timedelta(hours=24)
TOKEN_LIFETIME_ASSUMED = timedelta(days=60)

# Content publishing (Instagram API with Instagram Login, content-publishing guide).
CAPTION_MAX_CHARS = 2200
CAPTION_MAX_HASHTAGS = 30
CAPTION_MAX_MENTIONS = 20
CAROUSEL_MAX_ITEMS = 10
IMAGE_MAX_BYTES = 8 * 1024 * 1024  # JPEG only
IMAGE_MIN_WIDTH = 320
IMAGE_MAX_WIDTH = 1440
# Feed images: from 4:5 (portrait) to 1.91:1 (landscape).
IMAGE_MIN_RATIO = 4 / 5
IMAGE_MAX_RATIO = 1.91

# Quick replies: the tappable options under a message. Text only, they vanish after a tap.
QUICK_REPLY_MAX = 13
QUICK_REPLY_TITLE_MAX_CHARS = 20

# Reels (IG User Media reference, "Reel Specifications"). Checked without decoding: size,
# container, duration and the frame size read from the MP4/MOV headers. Codec, bitrate and frame
# rate (H.264 or HEVC, 25 Mbps, 23-60 fps) are left to Meta, which refuses the container.
REEL_MAX_BYTES = 300 * 1024 * 1024
REEL_MIN_DURATION = timedelta(seconds=3)
REEL_MAX_DURATION = timedelta(minutes=15)
# "Maximum columns (horizontal pixels): 1920".
REEL_MAX_WIDTH = 1920
# Accepted from 0.01:1 to 10:1; 9:16 fills the screen without crop or bars.
REEL_MIN_RATIO = 0.01
REEL_MAX_RATIO = 10.0
REEL_RECOMMENDED_RATIO = 9 / 16
# Meta suggests reading a container's status about once a minute.
CONTAINER_STATUS_INTERVAL = timedelta(minutes=1)
