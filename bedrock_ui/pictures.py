"通用图片控件，负责尺寸适配和后台解码。"
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from bedrock_ui.qt_api import ui as widgets

from PIL import Image
from bedrock_ui.qt_api import pil_pixmap

from bedrock_ui.motion import Motion


_workers = ThreadPoolExecutor(max_workers=4, thread_name_prefix="bedrock-image")


def submit_image(load, source, bounds):
    return _workers.submit(load, source, bounds)


def decode_image(stream, bounds):
    with Image.open(stream) as image:
        if image.width * image.height > 25_000_000:
            return None
        image.draft("RGB", bounds)
        image.thumbnail(bounds, Image.Resampling.LANCZOS)
        return image.convert("RGBA")


def load_local_image(source, bounds):
    try:
        return decode_image(Path(source), bounds)
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


class ImageView(widgets.Canvas):
    "按原比例显示图片，可提供后台加载函数和空状态提示。"

    def __init__(self, parent, *, width, height, bg, color, load=None, fallback="", icon=None, fit_height=False):
        super().__init__(parent, width=width, height=height, bg=bg, highlightthickness=0)
        self.bounds = width, height
        self.fit_height = fit_height
        self.reveal = Motion(self)
        self.placeholder_height = height
        self.load = load or load_local_image
        self.color, self.fallback, self.icon = color, fallback, icon
        self.future = self.timer = self.photo = None
        self.source = ""
        self.image = None
        self.bind("<Configure>", lambda event: self.redraw())
        self.bind("<Destroy>", self.stop, add="+")

    def stop(self, event=None):
        self.reveal.cancel()
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None
        if self.future is not None:
            self.future.cancel()
            self.future = None

    def show(self, source):
        if source == self.source and (self.future is not None or self.image is not None):
            return
        self.stop()
        self.source = source
        self.image = None
        if self.fit_height:
            self.configure(height=self.placeholder_height)
        if source:
            self.future = submit_image(self.load, source, self.bounds)
            self.timer = self.after(35, self.poll)
        self.redraw()

    def poll(self):
        self.timer = None
        if self.future.done():
            self.image = self.future.result()
            self.future = None
            self.redraw()
            if self.photo is not None and self.bounds[0] >= 64:
                self.reveal.play(0.16, self.move_picture)
        else:
            self.timer = self.after(70, self.poll)

    def move_picture(self, progress):
        self.coords("preview", self.winfo_width() // 2, self.winfo_height() // 2 + round(7 * (1 - progress)))

    def redraw(self):
        width, height = self.winfo_width(), self.winfo_height()
        self.delete("all")
        self.photo = None
        if self.image is not None:
            if self.fit_height and width > 1:
                proportional = round(min(width, self.image.width) * self.image.height / self.image.width)
                fitted = max(1, min(self.bounds[1], proportional))
                if fitted != int(self.cget("height")):
                    self.configure(height=fitted)
            resized = self.image.copy()
            resized.thumbnail((max(width, 1), max(height, 1)), Image.Resampling.BILINEAR)
            self.photo = pil_pixmap(resized, master=self)
        if self.photo or self.icon:
            self.create_image(width // 2, height // 2, image=self.photo or self.icon, tags="preview")
        elif self.fallback:
            text = ("正在加载图片…" if self.future else "图片暂时无法加载" if self.source else self.fallback)
            self.create_text(width // 2, height // 2, text=text, fill=self.color)
