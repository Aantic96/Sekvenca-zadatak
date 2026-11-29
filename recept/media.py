"""Uploaded and imported files: checked, cleaned and listed in the project's manifest."""

import hashlib
import io
import re
import struct
import subprocess
import tempfile
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

import httpx
from fontTools.ttLib import TTFont, TTLibError
from PIL import Image, ImageChops, ImageCms, ImageOps, UnidentifiedImageError

from recept.models import MediaItem, MediaKind
from recept.project import Project, safe_filename

MAX_IMAGE_BYTES = 15 * 1024 * 1024
MAX_VIDEO_BYTES = 100 * 1024 * 1024
REQUIRED_LETTERS = "čćžšđČĆŽŠĐ€"
FOLDERS: dict[str, str] = {"instagram": "instagram", "product": "products", "logo": "logo",
                           "reference": "references", "media": "media", "font": "fonts"}
VIDEO_SUFFIXES = (".mp4", ".mov", ".m4v", ".webm")
HEIC_BRANDS = (b"ftypheic", b"ftypheix", b"ftyphevc", b"ftypmif1", b"ftypmsf1", b"ftypheim", b"ftypheis")
GOOGLE_FONTS_LICENSE = "SIL Open Font License (Google Fonts)"


class UploadError(Exception):
    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


@dataclass
class VideoInfo:
    path: Path
    width: int
    height: int
    fps: float
    seconds: float
    codec: str
    pix_fmt: str
    has_audio: bool


def _register(project: Project, kind: MediaKind, path: Path, **meta) -> MediaItem:
    media = project.media()
    number = max((int(item.id[1:]) for item in media if item.id[1:].isdigit()), default=0) + 1
    item = MediaItem(
        id=f"M{number:02d}", kind=kind, file=path.relative_to(project.root).as_posix(),
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        source_url=meta.get("source_url"), license_note=meta.get("license_note"),
        width=meta.get("width"), height=meta.get("height"),
        is_label=meta.get("is_label", False), product_handle=meta.get("product_handle"),
    )
    project.save_media([*media, item])
    return item


def _folder(project: Project, kind: str) -> Path:
    folder = project.root / "inputs" / FOLDERS[kind]
    folder.mkdir(parents=True, exist_ok=True)
    return folder


# images

def _to_srgb(image: Image.Image, icc: bytes | None) -> tuple[Image.Image, bytes | None]:
    """Pixels converted from the photo's colour profile (phones use Display P3) to plain sRGB.

    Returns the image and the profile still to embed: none after a conversion, the original one if the
    profile could not be read, so the browser can still show the colours correctly.
    """
    if not icc:
        return image, None
    try:
        source = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        if image.mode == "P":
            image = image.convert("RGBA")
        mode = "RGBA" if image.mode == "RGBA" else "RGB"
        return ImageCms.profileToProfile(image, source, ImageCms.createProfile("sRGB"), outputMode=mode), None
    except (ImageCms.PyCMSError, OSError, ValueError, TypeError):
        return image, icc


def add_image(project: Project, kind: MediaKind, filename: str, data: bytes, *, source_url: str | None = None,
              license_note: str | None = None, is_label: bool = False, product_handle: str | None = None) -> MediaItem:
    """Store an image upright, in sRGB and without metadata (no location data reaches the repo or the ZIP)."""
    if len(data) > MAX_IMAGE_BYTES:
        raise UploadError("Slika je veća od 15 MB.")
    if filename.lower().endswith((".heic", ".heif")) or data[4:12] in HEIC_BRANDS:
        raise UploadError("HEIC slike nisu podržane. Spremi sliku kao JPG ili PNG i pokušaj ponovno.")
    try:
        Image.open(io.BytesIO(data)).verify()
        image = Image.open(io.BytesIO(data))
        image.load()
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError):
        raise UploadError(f"Datoteka {filename} nije ispravna slika (JPG, PNG, WebP ili AVIF).") from None
    if image.format not in ("JPEG", "MPO", "PNG", "WEBP", "AVIF"):  # AVIF and WebP are stored as PNG
        raise UploadError(f"Datoteka {filename} je zapravo u formatu {image.format}, a on nije podržan. "
                          "Spremi je kao JPG ili PNG (npr. snimkom zaslona) i pokušaj ponovno.")
    if image.format == "MPO":  # phone and camera JPEGs with a second image (preview or gain map)
        image.seek(0)
    upright, icc = _to_srgb(ImageOps.exif_transpose(image), image.info.get("icc_profile"))
    as_jpeg = image.format in ("JPEG", "MPO")
    stem = Path(filename).stem or "slika"
    path = _folder(project, kind) / safe_filename(stem + (".jpg" if as_jpeg else ".png"), _folder(project, kind))
    if as_jpeg:
        upright.convert("RGB").save(path, "JPEG", quality=95, subsampling=0, icc_profile=icc)
    else:
        upright.save(path, "PNG", icc_profile=icc)
    return _register(project, kind, path, source_url=source_url, license_note=license_note,
                     width=upright.width, height=upright.height, is_label=is_label, product_handle=product_handle)


def prepare_for_claude(path: Path, max_px: int = 1200, cache_dir: Path | None = None) -> Path:
    """A copy no larger than max_px on its long side; small files are sent as they are."""
    with Image.open(path) as image:
        if max(image.size) <= max_px and path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
            return path
        digest = hashlib.sha256(path.read_bytes()).hexdigest()[:20]
        folder = cache_dir or Path(tempfile.gettempdir()) / "recept-claude"
        folder.mkdir(parents=True, exist_ok=True)
        has_alpha = image.mode in ("RGBA", "LA", "P")
        target = folder / f"{digest}-{max_px}.{'png' if has_alpha or image.format == 'PNG' else 'jpg'}"
        if not target.exists():
            copy = ImageOps.exif_transpose(image)
            copy.thumbnail((max_px, max_px), Image.LANCZOS)
            if target.suffix == ".jpg":
                copy.convert("RGB").save(target, "JPEG", quality=90)
            else:
                copy.save(target, "PNG")
        return target


def thumbnail(path: Path, cache_dir: Path, key: str, size: int = 240) -> Path:
    """A small JPEG for previews and pickers, so a page of choices does not load every full photo."""
    target = cache_dir / f"{key[:20]}-{size}.jpg"
    if not target.exists():
        cache_dir.mkdir(parents=True, exist_ok=True)
        with Image.open(path) as image:
            copy = ImageOps.exif_transpose(image)
            copy.thumbnail((size, size), Image.LANCZOS)
            if copy.mode in ("RGBA", "LA", "P"):
                copy = copy.convert("RGBA")
                flat = Image.new("RGB", copy.size, "white")
                flat.paste(copy, mask=copy.getchannel("A"))
                copy = flat
            handle, temporary = tempfile.mkstemp(dir=cache_dir, suffix=".jpg")
            with open(handle, "wb") as file:  # several slides may ask for the same picture at once
                copy.convert("RGB").save(file, "JPEG", quality=82)
            Path(temporary).replace(target)
    return target


def trimmed(path: Path, cache_dir: Path | None = None, threshold: int = 24, margin: float = 0.06) -> Path:
    """A copy without a plain background margin, so a small pack in a big photo shows larger.

    Only pixels that match the border color are removed, plus a 6% margin is kept around the object,
    so the pack itself is never cut. Photos without such a margin are returned unchanged.
    """
    with Image.open(path) as image:
        rgb = image.convert("RGB")
    background = Image.new("RGB", rgb.size, tuple(int(edge_color(path)[i:i + 2], 16) for i in (1, 3, 5)))
    mask = ImageChops.difference(rgb, background).convert("L").point(lambda v: 255 if v > threshold else 0)
    box = mask.getbbox()
    if box is None:
        return path
    pad = round(max(box[2] - box[0], box[3] - box[1]) * margin)
    box = (max(0, box[0] - pad), max(0, box[1] - pad), min(rgb.width, box[2] + pad), min(rgb.height, box[3] + pad))
    if (box[2] - box[0]) * (box[3] - box[1]) >= 0.9 * rgb.width * rgb.height:
        return path
    folder = cache_dir or Path(tempfile.gettempdir()) / "recept-trim"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{hashlib.sha256(path.read_bytes()).hexdigest()[:20]}-trim.png"
    if not target.exists():
        rgb.crop(box).save(target, "PNG")
    return target


def _hex(rgb) -> str:
    return "#{:02X}{:02X}{:02X}".format(*rgb[:3])


def edge_color(path: Path) -> str:
    """Median color of a 2% border: used to extend flat photo backgrounds."""
    with Image.open(path) as image:
        rgb = image.convert("RGB")
    width, height = rgb.size
    band = max(1, round(min(width, height) * 0.02))
    pixels = []
    for box in ((0, 0, width, band), (0, height - band, width, height), (0, 0, band, height), (width - band, 0, width, height)):
        pixels.extend(rgb.crop(box).get_flattened_data())
    channels = [sorted(pixel[i] for pixel in pixels) for i in range(3)]
    return _hex([channel[len(channel) // 2] for channel in channels])


def candidate_colors(paths: list[Path], n: int = 8) -> list[str]:
    """The most common distinct colors across images. Claude picks the palette only from these."""
    counts: dict[tuple, int] = {}
    for path in paths:
        with Image.open(path) as image:
            small = image.convert("RGB")
        small.thumbnail((200, 200))
        quantized = small.quantize(colors=max(n, 2), method=Image.Quantize.MEDIANCUT)
        palette = quantized.getpalette()
        for count, index in quantized.getcolors() or []:
            color = tuple(palette[index * 3:index * 3 + 3])
            counts[color] = counts.get(color, 0) + count
    chosen: list[tuple] = []
    for color, _ in sorted(counts.items(), key=lambda item: -item[1]):
        if all(sum((a - b) ** 2 for a, b in zip(color, other)) > 24 ** 2 for other in chosen):
            chosen.append(color)
        if len(chosen) == n:
            break
    return [_hex(color) for color in chosen]


# fonts

def font_family(path: Path) -> str:
    names = TTFont(path)["name"]
    return str(names.getDebugName(16) or names.getDebugName(1))


def font_weight(path: Path) -> int:
    font = TTFont(path)
    return int(font["OS/2"].usWeightClass) if "OS/2" in font else 400


def font_missing(path: Path, text: str) -> list[str]:
    cmap = TTFont(path).getBestCmap() or {}
    seen = dict.fromkeys(ch for ch in text if not ch.isspace() and ord(ch) >= 32 and ch not in "️‍")
    return [ch for ch in seen if ord(ch) not in cmap]


def add_font(project: Project, filename: str, data: bytes, *, source_url: str | None = None,
             license_note: str | None = None) -> MediaItem:
    if not filename.lower().endswith((".ttf", ".otf")):
        raise UploadError("Font mora biti TTF ili OTF datoteka.")
    if len(data) > MAX_IMAGE_BYTES:
        raise UploadError("Font je veći od 15 MB.")
    try:
        cmap = TTFont(io.BytesIO(data)).getBestCmap() or {}
    except (TTLibError, AssertionError, KeyError, ValueError, struct.error):
        raise UploadError(f"Datoteka {filename} nije ispravan font.") from None
    missing = [ch for ch in REQUIRED_LETTERS if ord(ch) not in cmap]
    if missing:
        raise UploadError(f"Font nema slova: {', '.join(missing)}. Odaberi font s hrvatskim slovima.")
    folder = _folder(project, "font")
    path = folder / safe_filename(filename, folder)
    path.write_bytes(data)
    return _register(project, "font", path, source_url=source_url, license_note=license_note)


def fetch_google_font(project: Project, family: str, client: httpx.Client | None = None) -> list[MediaItem]:
    """Regular and bold files of a Google Font, checked for Croatian letters."""
    client = client or httpx.Client(timeout=30, follow_redirects=True, headers={"User-Agent": "recept/0.1"})
    query = urllib.parse.quote(family.strip()).replace("%20", "+")
    response = client.get(f"https://fonts.googleapis.com/css2?family={query}:wght@400;700")
    if response.status_code != 200:
        raise UploadError(f"Font „{family}” nije pronađen na Google Fonts.")
    faces = re.findall(r"font-weight:\s*(\d+);[^}]*?url\((https://[^)]+)\)", response.text)
    if not faces:
        raise UploadError(f"Font „{family}” nije pronađen na Google Fonts.")
    specimen = f"https://fonts.google.com/specimen/{query}"
    items = []
    for weight, url in faces:
        data = client.get(url).content
        name = f"{family}-{weight}.ttf"
        items.append(add_font(project, name, data, source_url=specimen, license_note=GOOGLE_FONTS_LICENSE))
    return items


# video

def ffmpeg() -> str:
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def video_info(path: Path) -> VideoInfo:
    text = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(path)], capture_output=True, text=True).stderr
    stream = re.search(r"Video: (?P<codec>\w+)[^,]*, (?P<pix>[a-z0-9]+)(?:\([^)]*\))?, (?P<w>\d{2,5})x(?P<h>\d{2,5})", text)
    duration = re.search(r"Duration: (\d+):(\d+):([\d.]+)", text)
    if not stream or not duration:
        raise UploadError(f"Datoteka {path.name} nije ispravan video.")
    width, height = int(stream["w"]), int(stream["h"])
    rotation = re.search(r"rotation of (-?\d+)", text)
    if rotation and abs(int(rotation[1])) % 180 == 90:
        width, height = height, width
    fps = re.search(r"(\d+(?:\.\d+)?) fps", text)
    hours, minutes, seconds = duration.groups()
    return VideoInfo(path=path, width=width, height=height, fps=float(fps[1]) if fps else 0.0,
                     seconds=int(hours) * 3600 + int(minutes) * 60 + float(seconds),
                     codec=stream["codec"], pix_fmt=stream["pix"], has_audio="Audio:" in text)


def without_tags(source: Path, target: Path) -> None:
    """A copy without location, dates, titles and chapters. Streams are copied unchanged; rotation is kept."""
    container = {".webm": "webm", ".mov": "mov"}.get(target.suffix.lower(), "mp4")
    command = [ffmpeg(), "-y", "-hide_banner", "-loglevel", "error", "-i", str(source),
               "-map", "0:V:0", "-map", "0:a?", "-c", "copy", "-map_metadata", "-1", "-map_chapters", "-1",
               "-fflags", "+bitexact", "-f", container, str(target)]
    done = subprocess.run(command, capture_output=True, text=True)
    if done.returncode != 0:
        target.unlink(missing_ok=True)
        raise UploadError(f"Video nije moguće spremiti bez metapodataka: {done.stderr.strip()[-300:]}")


def add_video(project: Project, filename: str, data: bytes, *, source_url: str | None = None,
              license_note: str | None = None) -> MediaItem:
    """Store a clip without its metadata, like photos: a phone video can carry the place it was filmed."""
    if not filename.lower().endswith(VIDEO_SUFFIXES):
        raise UploadError("Video mora biti MP4, MOV, M4V ili WebM.")
    if len(data) > MAX_VIDEO_BYTES:
        raise UploadError("Video je veći od 100 MB. Preuzmi HD verziju umjesto 4K.")
    folder = _folder(project, "media")
    path = folder / safe_filename(filename, folder)
    with tempfile.TemporaryDirectory(prefix="recept-video-") as temporary:
        original = Path(temporary) / f"original{path.suffix}"
        original.write_bytes(data)
        video_info(original)  # a clear message for files that are not videos
        without_tags(original, path)
    info = video_info(path)
    return _register(project, "media", path, source_url=source_url, license_note=license_note,
                     width=info.width, height=info.height)
