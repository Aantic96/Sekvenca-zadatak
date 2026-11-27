"""Small generated files for tests: images, fonts and a fake shop."""

import io
import json

import httpx
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from PIL import Image

CROATIAN = "čćžšđČĆŽŠĐ€"
BASIC = "".join(chr(c) for c in range(32, 127))


def image_bytes(width=200, height=100, color=(200, 30, 60), fmt="JPEG", orientation=None, gps=False) -> bytes:
    image = Image.new("RGB", (width, height), color)
    exif = Image.Exif()
    if orientation:
        exif[0x0112] = orientation
    if gps:
        exif[0x8825] = {1: "N", 2: (45.0, 48.0, 0.0)}
    buffer = io.BytesIO()
    image.save(buffer, fmt, exif=exif.tobytes() if (orientation or gps) else b"")
    return buffer.getvalue()


HEIC = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + b"\x00" * 64


def font_bytes(chars: str = BASIC + CROATIAN, family: str = "Test") -> bytes:
    """A real TrueType font whose glyphs are boxes, covering exactly `chars`."""
    names = [".notdef", *(f"u{ord(c):04X}" for c in chars)]
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap({ord(c): f"u{ord(c):04X}" for c in chars})
    glyphs = {}
    for name in names:
        pen = TTGlyphPen(None)
        pen.moveTo((50, 0)); pen.lineTo((50, 700)); pen.lineTo((550, 700)); pen.lineTo((550, 0)); pen.closePath()
        glyphs[name] = pen.glyph()
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics({name: (600, 50) for name in names})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": family, "styleName": "Regular"})
    builder.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200)
    builder.setupPost()
    buffer = io.BytesIO()
    builder.save(buffer)
    return buffer.getvalue()


def product(handle="apibites-sardina", title="ApiBites Sardina", price="5.50", available=True, images=2):
    return {
        "id": 1, "handle": handle, "title": title, "product_type": "Poslastice za pse",
        "body_html": "<p>prirodni keksi s propolisom za pse i mačke (98% mesa u sastavu, 40g)</p>",
        "updated_at": "2026-11-25T10:00:00+01:00",
        "variants": [{"title": "Default Title", "price": price, "available": available}],
        "images": [{"src": f"https://cdn.shopify.com/s/files/{handle}-{n}.jpg?v=1", "width": 2000, "height": 2000}
                   for n in range(images)],
    }


class Shop:
    """A fake Shopify store: answers /products.json and image URLs, and counts requests."""

    def __init__(self, products=None, status=200, retry_after="0", html=False):
        self.products = products if products is not None else [product()]
        self.status, self.retry_after, self.html = status, retry_after, html
        self.requests: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(str(request.url))
        if request.url.host == "cdn.shopify.com":
            return httpx.Response(200, content=image_bytes(400, 400))
        if self.status != 200:
            return httpx.Response(self.status, headers={"Retry-After": self.retry_after})
        if self.html:
            return httpx.Response(200, text="<html>not a shop</html>")
        page = int(request.url.params.get("page", "1"))
        items = self.products if page == 1 else []
        return httpx.Response(200, content=json.dumps({"products": items}))

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))
