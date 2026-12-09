"""Photo handling: saving uploads, background removal, and resizing for Claude."""
import io
import shutil
from pathlib import Path

import pillow_heif
from PIL import Image, ImageEnhance, ImageOps

pillow_heif.register_heif_opener()  # lets Pillow open iPhone HEIC photos

STORE_MAX_SIDE = 3000  # big enough for any resale site, small enough to keep disk use sane
CANVAS = 1600  # white square size for the main photo (eBay recommends 1600px)
PADDING = 0.08  # 8% white margin on each side
CLAUDE_MAX_SIDE = 1568  # Claude downsizes anything larger anyway, so we send this size

_rembg_session = None


def save_upload(data: bytes, dest: Path) -> None:
    """Save an uploaded photo as a JPEG, rotated the right way up."""
    img = Image.open(io.BytesIO(data))
    img = ImageOps.exif_transpose(img)  # phones store rotation as a flag; apply it for real
    img = img.convert("RGB")
    img.thumbnail((STORE_MAX_SIDE, STORE_MAX_SIDE))
    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest, "JPEG", quality=92)


def make_cutout(src: Path, dest: Path) -> None:
    """Remove the background and centre the item on a white square."""
    global _rembg_session
    from rembg import new_session, remove  # imported here: loading it takes a few seconds

    if _rembg_session is None:
        # First run downloads the model (~180 MB) into ~/.u2net
        _rembg_session = new_session("isnet-general-use")

    img = Image.open(src).convert("RGB")
    work = img.copy()
    work.thumbnail((CANVAS, CANVAS))
    cut = remove(work, session=_rembg_session)  # RGBA: transparent where background was

    # Crop to the item itself (ignore near-transparent specks)
    mask = cut.getchannel("A").point(lambda a: 255 if a > 20 else 0)
    bbox = mask.getbbox()
    if not bbox:
        raise ValueError("Background removal found no item in the photo")
    cut = cut.crop(bbox)

    inner = int(CANVAS * (1 - 2 * PADDING))
    scale = inner / max(cut.size)
    cut = cut.resize((max(1, round(cut.width * scale)), max(1, round(cut.height * scale))), Image.LANCZOS)

    canvas = Image.new("RGB", (CANVAS, CANVAS), "white")
    canvas.paste(cut, ((CANVAS - cut.width) // 2, (CANVAS - cut.height) // 2), cut)
    dest.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(dest, "JPEG", quality=95, optimize=True)


def _pristine(path: Path) -> Path:
    """The untouched copy of a photo, made the first time it's edited."""
    keep = path.with_name(path.stem + "_pristine.jpg")
    if not keep.exists():
        shutil.copy2(path, keep)
    return keep


def _turned(path: Path, rotation: int, flipped: bool) -> Image.Image:
    img = Image.open(_pristine(path)).convert("RGB")
    if flipped:
        img = ImageOps.mirror(img)
    if rotation:
        img = img.rotate(-rotation, expand=True)  # Pillow turns counter-clockwise, so negate
    return img


def uncropped_preview(path: Path, rotation: int, flipped: bool, max_side: int = 1400) -> bytes:
    """The whole photo (rotated/flipped, not cropped) for the crop screen."""
    img = _turned(path, rotation, flipped)
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return buf.getvalue()


def apply_edits(
    path: Path,
    rotation: int,
    flipped: bool,
    brightness: float,
    crop: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
    keep_white: bool = False,
) -> None:
    """Re-create `path` from its untouched copy with the given edits.

    Order: flip -> rotate -> crop -> brightness. crop is (x, y, w, h) as fractions.
    keep_white: for the white-background version, so "darker" darkens only the item
    and the background stays pure white.
    """
    img = _turned(path, rotation, flipped)
    if crop != (0.0, 0.0, 1.0, 1.0):
        x, y, w, h = crop
        W, H = img.size
        img = img.crop((round(x * W), round(y * H), round((x + w) * W), round((y + h) * H)))
    if brightness != 1.0:
        brighter = ImageEnhance.Brightness(img).enhance(brightness)
        if keep_white:
            # Pixels that were (near) white stay white
            white = img.convert("L").point(lambda v: 255 if v >= 248 else 0)
            brighter.paste((255, 255, 255), mask=white)
        img = brighter
    img.save(path, "JPEG", quality=95 if keep_white else 92)


def for_claude(path: Path) -> bytes:
    """A smaller JPEG copy to send to Claude (cheaper and faster, no quality loss for reading)."""
    img = Image.open(path).convert("RGB")
    img.thumbnail((CLAUDE_MAX_SIDE, CLAUDE_MAX_SIDE))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return buf.getvalue()
