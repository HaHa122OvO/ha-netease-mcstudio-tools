"在 Qt 子窗口中显示带深度测试的 OpenGL 方块模型。"
import ctypes as c
from contextlib import contextmanager
from ctypes import wintypes as w
from math import hypot, radians, sqrt, tan

import pywintypes
import win32api
import win32con
import win32gui
from bedrock_ui.qt_api import ui as widgets
from bedrock_ui.qt_core import Qt

from PIL import Image

from .scene import SHADES, camera_axes, dot, face_vertices, pick_block, section_faces


class PixelFormat(c.Structure):
    _fields_ = [
        ("size", w.WORD), ("version", w.WORD), ("flags", w.DWORD),
        *((name, w.BYTE) for name in ("pixel_type", "color_bits", "red_bits", "red_shift", "green_bits", "green_shift",
                                      "blue_bits", "blue_shift", "alpha_bits", "alpha_shift", "accum_bits", "accum_red",
                                      "accum_green", "accum_blue", "accum_alpha", "depth_bits", "stencil_bits",
                                      "aux_buffers", "layer_type", "reserved")),
        ("layer_mask", w.DWORD), ("visible_mask", w.DWORD), ("damage_mask", w.DWORD),
    ]


def graphics_api():
    user, gdi, driver = (c.WinDLL(name) for name in ("user32", "gdi32", "opengl32"))
    uint, integer, floating, double, pointer = c.c_uint, c.c_int, c.c_float, c.c_double, c.c_void_p
    hd, hwnd = w.HDC, w.HWND

    def bind(dll, declarations):
        for key, returns, *arguments in declarations:
            method = getattr(dll, key)
            method.restype, method.argtypes = returns, arguments

    bind(user, [("GetDC", hd, hwnd), ("ReleaseDC", integer, hwnd, hd)])
    bind(gdi, [("ChoosePixelFormat", integer, hd, c.POINTER(PixelFormat)),
               ("SetPixelFormat", w.BOOL, hd, integer, c.POINTER(PixelFormat)),
               ("SwapBuffers", w.BOOL, hd)])
    bind(driver, [
        ("wglCreateContext", pointer, hd), ("wglDeleteContext", w.BOOL, pointer),
        ("wglMakeCurrent", w.BOOL, hd, pointer),
        ("wglGetProcAddress", pointer, c.c_char_p),
        ("glViewport", None, integer, integer, integer, integer),
        ("glClearColor", None, floating, floating, floating, floating),
        ("glClear", None, uint), ("glEnable", None, uint), ("glDisable", None, uint),
        ("glAlphaFunc", None, uint, floating), ("glBlendFunc", None, uint, uint),
        ("glDepthMask", None, c.c_ubyte),
        ("glClipPlane", None, uint, c.POINTER(double)),
        ("glMatrixMode", None, uint), ("glLoadIdentity", None),
        ("glPushMatrix", None), ("glPopMatrix", None),
        ("glOrtho", None, *([double] * 6)), ("glFrustum", None, *([double] * 6)),
        ("glMultMatrixf", None, c.POINTER(floating)), ("glTranslatef", None, floating, floating, floating),
        ("glColor3f", None, floating, floating, floating),
        ("glBindTexture", None, uint, uint), ("glGenTextures", None, integer, c.POINTER(uint)),
        ("glDeleteTextures", None, integer, c.POINTER(uint)),
        ("glTexParameteri", None, uint, uint, integer),
        ("glTexEnvi", None, uint, uint, integer),
        ("glTexImage2D", None, uint, integer, integer, integer, integer, integer, uint, uint, pointer),
        ("glInterleavedArrays", None, uint, integer, pointer), ("glDrawArrays", None, uint, integer, integer),
        ("glDisableClientState", None, uint),
        ("glLineWidth", None, floating), ("glBegin", None, uint), ("glVertex3f", None, floating, floating, floating),
        ("glEnd", None), ("glReadPixels", None, integer, integer, integer, integer, uint, uint, pointer),
        ("glGetString", c.c_char_p, uint),
        ("glGetError", uint), ("glGetIntegerv", None, uint, c.POINTER(integer)),
    ])
    return user, gdi, driver


class Surface:
    "管理子窗口的像素格式和纹理生命周期。"

    def __init__(self, hwnd):
        self.user, self.gdi, self.gl = graphics_api()
        self.hwnd = hwnd
        self.context = None
        self.dc = self.user.GetDC(hwnd)
        fmt = PixelFormat(size=c.sizeof(PixelFormat), version=1, flags=0x25, color_bits=32, alpha_bits=8, depth_bits=24)
        pixel = self.gdi.ChoosePixelFormat(self.dc, c.byref(fmt)) if self.dc else 0
        if not pixel or not self.gdi.SetPixelFormat(self.dc, pixel, c.byref(fmt)):
            self.close()
            raise ValueError("无法初始化 3D 视口的像素格式")
        self.context = self.gl.wglCreateContext(self.dc)
        if not self.context:
            self.close()
            raise ValueError("无法创建 OpenGL 视口")
        self.textures = {}
        self.transparent = set()
        self.centers = {}
        self.activate()
        self.gl.glEnable(0x0B71)  # 深度测试
        self.gl.glEnable(0x0BC0)  # 丢弃贴图透明像素
        self.gl.glAlphaFunc(0x0204, 0.15)
        self.gl.glBlendFunc(0x0302, 0x0303)

    def activate(self):
        if not self.gl.wglMakeCurrent(self.dc, self.context):
            raise ValueError("无法激活 OpenGL 视口")

    def upload(self, scene):
        self.activate()
        if self.textures:
            self.gl.glDeleteTextures(len(self.textures), (c.c_uint * len(self.textures))(*self.textures.values()))
            self.textures.clear()
        self.transparent.clear()
        self.centers.clear()
        for name, image in scene.materials.images.items():
            image, transparent = prepare_texture(name, image)
            if transparent:
                self.transparent.add(name)
            self.upload_texture(name, image, wrap=0x2900)
        for (name, side), vertices in scene.batches.items():
            if name in self.transparent:
                count = len(vertices) // 5
                self.centers[(name, side)] = tuple(sum(vertices[i::5]) / count for i in (2, 3, 4))

    def upload_texture(self, key, image, *, wrap, pixels=None):
        texture = c.c_uint()
        self.gl.glGenTextures(1, c.byref(texture))
        self.gl.glBindTexture(0x0DE1, texture.value)
        for parameter in (0x2800, 0x2801):
            self.gl.glTexParameteri(0x0DE1, parameter, 0x2600)
        for parameter in (0x2802, 0x2803):
            self.gl.glTexParameteri(0x0DE1, parameter, wrap)
        pixels = image.tobytes() if pixels is None else pixels
        self.gl.glTexImage2D(0x0DE1, 0, 0x1908, *image.size, 0, 0x1908, 0x1401, pixels)
        self.textures[key] = texture.value

    def read_image(self, width, height):
        pixels = c.create_string_buffer(width * height * 4)
        self.gl.glReadPixels(0, 0, width, height, 0x1908, 0x1401, pixels)
        return Image.frombytes("RGBA", (width, height), pixels.raw, "raw", "RGBA", 0, -1)

    def close(self):
        if self.context:
            self.gl.wglMakeCurrent(None, None)
            self.gl.wglDeleteContext(self.context)
            self.context = None
        if self.dc:
            self.user.ReleaseDC(self.hwnd, self.dc)
            self.dc = None


def prepare_texture(name, image):
    """按原版视口的透明规则和尺寸准备贴图。"""
    alpha = image.getchannel("A")
    transparent = alpha.getextrema() != (255, 255) and (
        any(key in name[0].lower() for key in ("glass", "water", "ice", "slime", "honey"))
        or len(alpha.getcolors(3) or ()) != 2
    )
    dimensions = tuple(1 << (side - 1).bit_length() for side in image.size)
    if dimensions != image.size:
        image = image.resize(dimensions, Image.Resampling.NEAREST)
    return image, transparent


@contextmanager
def hidden_surface(width, height):
    """在调用线程创建不可见的原生窗口和 OpenGL 缓冲区。"""
    window = None
    try:
        window = win32gui.CreateWindowEx(0, "Static", "", win32con.WS_POPUP, 0, 0, width, height,
                                        None, None, win32api.GetModuleHandle(None), None)
        surface = Surface(window)
        try:
            yield surface
        finally:
            surface.close()
    except (pywintypes.error, c.ArgumentError) as error:
        raise ValueError(f"无法使用离屏 OpenGL · {error}") from error
    finally:
        if window is not None:
            win32gui.DestroyWindow(window)


class StructureRenderer:
    """在编辑器和离屏缓冲区使用同一套结构绘制和相机。"""

    def __init__(self, scene=None, surface=None):
        self.scene, self.surface = scene, surface
        self.section, self.section_batches = None, {}
        self.zoom = 1.0
        self.perspective = self.transparent_background = self.show_grid = self.show_bounds = False
        self.lighting = True
        self.eye = None
        self.fov, self.far = 80, 64
        self.background = (0.145, 0.165, 0.175, 1)

    def capture(self, width, height, angles, zoom=1.0, pan=(0.0, 0.0)):
        self.paint(width, height, *angles, zoom, pan)
        return self.surface.read_image(width, height)

    def scale(self, width, height, zoom=None):
        low, high = self.scene.bounds
        diameter = sqrt(sum((a-b)**2 for a, b in zip(low, high)))
        return max(1e-6, diameter * 0.58 / (min(width, height)/2) / (zoom if zoom is not None else self.zoom))

    def begin_frame(self, width, height, yaw, pitch, zoom=1.0, pan=(0, 0)):
        width, height = max(1, width), max(1, height)
        self.surface.activate()
        gl = self.surface.gl
        gl.glViewport(0, 0, width, height)
        gl.glClearColor(0,0,0,0) if self.transparent_background else gl.glClearColor(*self.background)
        gl.glClear(0x4100)
        gl.glMatrixMode(0x1701)
        gl.glLoadIdentity()
        if self.eye is not None:
            near = 0.05
            x = near * tan(radians(self.fov / 2))
            y = x * height / width
            gl.glFrustum(-x, x, -y, y, near, self.far)
        else:
            scale = self.scale(width, height, zoom)
            px, py = width * scale / 2, height * scale / 2
            gx, gy = pan
            depth = sum(self.scene.structure.size) + 100
            distance = max(1.0, 2.8 * min(px, py))
            if self.perspective:
                gl.glFrustum((-px-gx)/distance,(px-gx)/distance,(-py-gy)/distance,(py-gy)/distance,1,depth*4)
            else:
                gl.glOrtho(-px-gx,px-gx,-py-gy,py-gy,-depth,depth)

        gl.glMatrixMode(0x1700)
        gl.glLoadIdentity()
        if self.perspective and self.eye is None:
            gl.glTranslatef(0,0,-distance)
        right, up, toward = camera_axes(yaw, pitch)
        matrix = [value for i in range(3) for value in (right[i], up[i], toward[i], 0)] + [0, 0, 0, 1]
        gl.glMultMatrixf((c.c_float * 16)(*matrix))
        if self.eye is None:
            low, high = self.scene.bounds
            gl.glTranslatef(*(-(a+b)/2 for a, b in zip(low, high)))
        else:
            gl.glTranslatef(*(-value for value in self.eye))
        return right, up, toward

    def paint(self, width, height, yaw, pitch, zoom, pan, selection=None):
        _, _, toward = self.begin_frame(width, height, yaw, pitch, zoom, pan)
        gl = self.surface.gl
        if self.section:
            axis, coordinate = self.section
            plane = (c.c_double * 4)(0, 0, 0, coordinate + 0.00001)
            plane[axis] = -1
            gl.glClipPlane(0x3000, plane)
            gl.glEnable(0x3000)
        for key, vertices in self.scene.batches.items():
            if key[0] not in self.surface.transparent:
                self.draw_batch(key, vertices)
        if self.surface.centers:
            gl.glEnable(0x0BE2)
            gl.glDepthMask(False)
            for key in sorted(self.surface.centers, key=lambda key: dot(toward, self.surface.centers[key])):
                self.draw_batch(key, self.scene.batches[key])
            gl.glDepthMask(True)
            gl.glDisable(0x0BE2)
        for key, vertices in self.section_batches.items():
            self.draw_batch(key, vertices)
        gl.glDisable(0x3000)
        gl.glDisable(0x0DE1)
        if self.show_grid or self.show_bounds:
            self.guides()
        if selection is not None:
            self.outline(selection)

    def guides(self):
        gl = self.surface.gl
        sx,sy,sz = self.scene.structure.size
        gl.glDisableClientState(0x8074)
        gl.glDisableClientState(0x8078)
        gl.glColor3f(0.48,0.56,0.62)
        gl.glLineWidth(1.0)
        if self.show_grid:
            gl.glBegin(0x0001)
            for x in range(0,sx+1,max(1,sx//64)):
                gl.glVertex3f(x,-0.015,0)
                gl.glVertex3f(x,-0.015,sz)
            for z in range(0,sz+1,max(1,sz//64)):
                gl.glVertex3f(0,-0.015,z)
                gl.glVertex3f(sx,-0.015,z)
            gl.glEnd()
        if self.show_bounds:
            for side in range(6):
                gl.glBegin(0x0002)
                for coordinate in face_vertices((0,0,0,sx,sy,sz),side):
                    gl.glVertex3f(*coordinate)
                gl.glEnd()


    def bind_material(self, key):
        name, side = key
        gl = self.surface.gl
        if name:
            gl.glEnable(0x0DE1)
            gl.glBindTexture(0x0DE1, self.surface.textures[name])
            brightness, face = divmod(side, 30)
            tone = SHADES[face % 6] * (1 - 0.09 * (face // 6)) if self.lighting and len(name) == 2 else 1.0
            if self.lighting and brightness:
                tone *= max(0.10, (16 - brightness) / 16)
            gl.glColor3f(tone, tone, tone)
        else:
            gl.glDisable(0x0DE1)
            gl.glColor3f(0.52, 0.40, 0.55)

    def draw_batch(self, key, vertices):
        self.bind_material(key)
        gl = self.surface.gl
        gl.glInterleavedArrays(0x2A27, 0, vertices.buffer_info()[0])
        gl.glDrawArrays(0x0007, 0, len(vertices)//5)

    def outline(self, selection):
        gl = self.surface.gl
        gl.glDisable(0x0B71)
        gl.glColor3f(0.7, 1.0, 0.8)
        gl.glLineWidth(1.7)
        for side in range(6):
            gl.glBegin(0x0002)
            for coordinate in face_vertices((-0.01, -0.01, -0.01, 1.01, 1.01, 1.01), side):
                gl.glVertex3f(*(a+b for a,b in zip(coordinate, selection)))
            gl.glEnd()
        gl.glEnable(0x0B71)

class StructureViewport(widgets.Frame, StructureRenderer):
    "正交 3D 视口，支持绕模型转动、平移、缩放及方块拾取。"

    def __init__(self, owner, selected, failure):
        super().__init__(owner, width=550, height=450)
        StructureRenderer.__init__(self)
        # 原生窗口的 OpenGL 缓冲由视口接管，避免焦点变化时被 Qt 背景覆盖。
        self.setAttribute(Qt.WA_NativeWindow)
        self.setAttribute(Qt.WA_PaintOnScreen)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.selected_callback, self.failure = selected, failure
        self.job = self.drag = self.selection = None
        self.broken = False
        self.yaw, self.pitch = 38, 30
        self.zoom, self.pan = 1.0, (0.0, 0.0)
        self.bind("<Map>", self.schedule)
        self.bind("<Expose>", self.schedule)
        self.bind("<Configure>", self.schedule)
        self.bind("<Destroy>", self.destroy_surface)
        for mouse_button in (1, 2, 3):
            self.bind(f"<ButtonPress-{mouse_button}>", self.start_drag)
            self.bind(f"<B{mouse_button}-Motion>", self.motion)
            self.bind(f"<ButtonRelease-{mouse_button}>", self.finish_drag)
        self.bind("<MouseWheel>", self.wheel)

    def paintEngine(self):
        return None

    def paintEvent(self, _event):
        self.schedule()

    def framebuffer_size(self):
        ratio = self.devicePixelRatioF()
        return max(1, round(self.width() * ratio)), max(1, round(self.height() * ratio))

    def set_scene(self, scene):
        self.scene, self.selection = scene, None
        self.section = None
        self.section_batches = {}
        if self.surface is not None:
            self.surface.upload(scene)
        self.reset()

    def set_section(self, axis=None, coordinate=None):
        section = (axis, coordinate) if axis is not None and self.scene and coordinate < self.scene.structure.size[axis] else None
        if section == self.section:
            return
        self.section = section
        self.section_batches = section_faces(self.scene, *section) if section else {}
        if section and self.selection and self.selection[axis] >= coordinate:
            self.selection = None
            self.selected_callback(None)
        self.schedule()

    def reset(self):
        self.yaw, self.pitch = 38, 30
        self.zoom, self.pan = 1.0, (0.0, 0.0)
        self.schedule()

    def orientation(self, yaw, pitch):
        self.yaw, self.pitch = yaw, pitch
        self.zoom, self.pan = 1.0, (0.0, 0.0)
        self.schedule()

    def schedule(self, _event=None):
        if self.job is None and self.scene and not self.broken and self.winfo_ismapped():
            self.job = self.after(15, self.redraw)

    def redraw(self):
        self.job = None
        if not self.winfo_ismapped():
            return
        try:
            if self.surface is None:
                self.surface = Surface(self.winfo_id())
                self.surface.upload(self.scene)
            self.paint(*self.framebuffer_size(), self.yaw, self.pitch, self.zoom, self.pan, self.selection)
            self.surface.gdi.SwapBuffers(self.surface.dc)
        except (OSError, ValueError, c.ArgumentError) as error:
            self.broken = True
            self.failure(str(error))

    def start_drag(self, event):
        if self.scene is None:
            return
        self.focus_set()
        self.drag = event.num, event.x, event.y, self.yaw, self.pitch, self.pan, False
        return "break"

    def motion(self, event):
        if not self.drag:
            return
        mode, x, y, yaw, pitch, pan, moved = self.drag
        dx, dy = event.x - x, event.y - y
        if not moved and hypot(dx, dy) < 4:
            return
        self.drag = (*self.drag[:-1], True)
        if mode == 1:
            self.yaw = (yaw + dx * 0.6) % 360
            self.pitch = max(-89, min(89, pitch + dy * 0.6))
        else:
            scale = self.scale(max(1, self.winfo_width()), max(1, self.winfo_height()))
            self.pan = pan[0] + dx * scale, pan[1] - dy * scale
        self.schedule()
        return "break"

    def finish_drag(self, event):
        drag, self.drag = self.drag, None
        if drag and drag[0] == 1 and not drag[-1]:
            self.pick(event.x, event.y)
        return "break"

    def wheel(self, event):
        if self.scene is not None:
            self.zoom = max(0.08, min(40, self.zoom * 1.14 ** max(-4, min(4, event.delta/120))))
            self.schedule()

    def pick(self, x, y):
        if self.scene is None:
            return
        width, height = max(1, self.winfo_width()), max(1, self.winfo_height())
        scale = self.scale(width, height)
        right, up, toward = camera_axes(self.yaw, self.pitch)
        low, high = self.scene.bounds
        dx = (x-width/2)*scale - self.pan[0]
        dy = (height/2-y)*scale - self.pan[1]
        distance = sum(self.scene.structure.size) + 10
        origin = tuple((low[i]+high[i])/2 + dx*right[i] + dy*up[i] + distance*toward[i] for i in range(3))
        hit = pick_block(self.scene.structure, origin, tuple(-part for part in toward), self.section)
        self.selection = hit[0] if hit else None
        self.selected_callback(hit)
        self.schedule()

    def destroy_surface(self, event):
        if event.widget is self:
            if self.job is not None:
                self.after_cancel(self.job)
            if self.surface is not None:
                self.surface.close()
                self.surface = None
