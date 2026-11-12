"""Port of `backend/src/lib/imageValidation.ts`: the type of an upload from its bytes, never from what the client claimed.

shortcut: a signature check, not a full decode, so a truncated file with a valid signature passes (as in the reference);
upgrade to a real decode if that matters.
"""

PNG_SIGNATURE = bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A])


def sniff_image_type(data: bytes) -> str | None:
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:8] == PNG_SIGNATURE:
        return "png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


IMAGE_TYPES = ("jpeg", "png", "webp")
IMAGE_MIME_TYPES = tuple(f"image/{kind}" for kind in IMAGE_TYPES)
