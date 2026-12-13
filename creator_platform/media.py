"后台解码平台图片，主线程只更新 Tk 画布。"
from functools import lru_cache
from io import BytesIO
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

from PIL import Image

from bedrock_ui.pictures import ImageView, decode_image, load_local_image, submit_image


_domains = ("netease.com", "163.com", "126.net", "127.net")
_byte_limit = 12 * 1024 * 1024


def image_url(value):
    if isinstance(value, dict):
        try:
            body = json.loads(value["body"])
            value = body["url"]
        except (KeyError, TypeError, ValueError):
            return ""
    if not isinstance(value, str):
        return ""
    if value.startswith("//"):
        value = "https:" + value
    try:
        url = urlsplit(value)
        host = url.hostname or ""
        if (url.scheme == "https" and not url.username and not url.password and url.port in (None, 443)
                and any(host.endswith("." + domain) or host == domain for domain in _domains)):
            return value
    except ValueError:
        pass
    return ""


class _ImageRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if image_url(newurl):
            return super().redirect_request(req, fp, code, msg, headers, newurl)
        return None


def _fetch_image_bytes(url):
    with build_opener(_ImageRedirect()).open(url, timeout=12) as response:
        data = response.read(_byte_limit + 1)
    if len(data) > _byte_limit:
        raise ValueError("原图超过图片大小上限。")
    return data


def _read_original(source, _):
    if isinstance(source, Path):
        with source.open("rb") as stream:
            data = stream.read(_byte_limit + 1)
        if len(data) > _byte_limit:
            raise ValueError("原图超过图片大小上限。")
    else:
        url = image_url(source)
        if not url:
            raise ValueError("原图地址无效。")
        data = _fetch_image_bytes(url)
    with Image.open(BytesIO(data)) as image:
        extension = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "GIF": ".gif",
                     "BMP": ".bmp", "TIFF": ".tiff", "ICO": ".ico"}.get(image.format)
        if extension is None:
            raise ValueError(f"无法识别原图格式 {image.format}。")
        image.verify()
    return data, extension


def _write_original(destination, data):
    temporary = None
    try:
        with NamedTemporaryFile(dir=destination.parent, prefix=".ha-image-", delete=False) as output:
            temporary = Path(output.name)
            output.write(data)
        temporary.replace(destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def fetch_original(source):
    return submit_image(_read_original, source, None)


def save_original(destination, data):
    return submit_image(_write_original, destination, data)


@lru_cache(maxsize=40)
def _remote_image(url, bounds):
    return decode_image(BytesIO(_fetch_image_bytes(url)), bounds)


def _load(source, bounds):
    try:
        if isinstance(source, Path):
            return load_local_image(source, bounds)
        return _remote_image(source, bounds)
    except (OSError, ValueError, Image.DecompressionBombError):
        return None

def artwork_cover(item):
    for key in ("icon_url", "title_image_url"):
        if url := image_url(item.get(key)):
            return url
    return ""


def request_thumbnail(url, size):
    return submit_image(_load, url, (size, size))


class ImagePreview(ImageView):
    "使用通用图片控件显示网易平台资源和待上传的本机图片。"

    def __init__(self, parent, **options):
        super().__init__(parent, load=_load, **options)

    def show(self, source):
        super().show(source if isinstance(source, Path) else image_url(source))
