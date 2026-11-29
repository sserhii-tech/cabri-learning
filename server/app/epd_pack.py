from PIL import Image
from app.models import Orientation, PixelFormat

PANEL_WIDTH = 800
PANEL_HEIGHT = 480
FRAME_BYTES_1BIT = (PANEL_WIDTH * PANEL_HEIGHT) // 8      # 48,000 bytes
FRAME_BYTES_4GRAY = (PANEL_WIDTH * PANEL_HEIGHT) // 4     # 96,000 bytes
GRAY_LEVELS = (0, 85, 170, 255)


def to_panel_image(img: Image.Image, orientation: Orientation) -> Image.Image:
    """Convert a logical portrait/landscape image into the 800x480 physical panel image."""
    gray = img.convert("L")
    if orientation == "portrait":
        if gray.size != (PANEL_HEIGHT, PANEL_WIDTH):
            gray = gray.resize((PANEL_HEIGHT, PANEL_WIDTH))
        # Rotate 90 deg CCW so portrait bottom bezel maps to landscape right bezel
        return gray.transpose(Image.Transpose.ROTATE_90)
    if gray.size != (PANEL_WIDTH, PANEL_HEIGHT):
        gray = gray.resize((PANEL_WIDTH, PANEL_HEIGHT))
    return gray


def pack_1bit(panel_img: Image.Image) -> bytes:
    """Pack an 800x480 panel image into 48,000 bytes (1-bit MSB first, 1=white, 0=black)."""
    if panel_img.size != (PANEL_WIDTH, PANEL_HEIGHT):
        raise ValueError(f"Expected {(PANEL_WIDTH, PANEL_HEIGHT)}, got {panel_img.size}")
    bw = panel_img.convert("L").point(lambda p: 255 if p >= 128 else 0, mode="1")
    return bw.tobytes()


def unpack_1bit(buf: bytes) -> Image.Image:
    """Unpack 48,000 bytes of 1-bit EPD data into an 800x480 grayscale Image."""
    if len(buf) != FRAME_BYTES_1BIT:
        raise ValueError(f"Expected {FRAME_BYTES_1BIT} bytes, got {len(buf)}")
    return Image.frombytes("1", (PANEL_WIDTH, PANEL_HEIGHT), buf).convert("L")


def pack_4gray(panel_img: Image.Image) -> bytes:
    """Pack an 800x480 panel image into 96,000 bytes (2-bit 4-gray MSB first)."""
    if panel_img.size != (PANEL_WIDTH, PANEL_HEIGHT):
        raise ValueError(f"Expected {(PANEL_WIDTH, PANEL_HEIGHT)}, got {panel_img.size}")
    pixels = panel_img.convert("L").tobytes()
    out = bytearray(FRAME_BYTES_4GRAY)
    for i in range(0, len(pixels), 4):
        b = 0
        for j in range(4):
            p = pixels[i + j]
            q = 0 if p < 43 else (1 if p < 128 else (2 if p < 213 else 3))
            b = (b << 2) | q
        out[i >> 2] = b
    return bytes(out)


def unpack_4gray(buf: bytes) -> Image.Image:
    """Unpack 96,000 bytes of 2-bit 4-gray EPD data into an 800x480 grayscale Image."""
    if len(buf) != FRAME_BYTES_4GRAY:
        raise ValueError(f"Expected {FRAME_BYTES_4GRAY} bytes, got {len(buf)}")
    pixels = bytearray(PANEL_WIDTH * PANEL_HEIGHT)
    idx = 0
    for byte in buf:
        pixels[idx] = GRAY_LEVELS[(byte >> 6) & 3]
        pixels[idx + 1] = GRAY_LEVELS[(byte >> 4) & 3]
        pixels[idx + 2] = GRAY_LEVELS[(byte >> 2) & 3]
        pixels[idx + 3] = GRAY_LEVELS[byte & 3]
        idx += 4
    return Image.frombytes("L", (PANEL_WIDTH, PANEL_HEIGHT), bytes(pixels))


def encode_frame(img: Image.Image, orientation: Orientation, pixel_format: PixelFormat) -> bytes:
    """Rotate/resize if needed and pack an image into 1-bit or 4-gray EPD bytes."""
    panel = to_panel_image(img, orientation)
    return pack_1bit(panel) if pixel_format == "1bit" else pack_4gray(panel)
