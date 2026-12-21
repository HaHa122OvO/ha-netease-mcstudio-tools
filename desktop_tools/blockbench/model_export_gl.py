"""在 Windows 离屏缓冲区绘制带二值透明贴图的模型。"""

import ctypes as c
from itertools import groupby

import numpy as np

from structure_preview.viewport import hidden_surface
from .model_renderer import _quad_vertices


def rasterize(quads, images, resolutions, edge):
    """使用与软件渲染相同的投影、UV 和光照，输出 RGBA 像素。"""
    vertices = []
    for tri, uv, size, rotation, index, light in quads:
        corners, coords = _quad_vertices(tri, uv, size, rotation, resolutions[index])
        vertices.append(((index, light), np.column_stack((coords, corners))[[0, 1, 3, 2]]))
    positions = np.concatenate([face[:, 4] for _, face in vertices])
    low, high = positions.min(), positions.max()
    center = (low + high) / 2
    depth = max(1.0, high - low)

    with hidden_surface(edge, edge) as surface:
        gl = surface.gl
        alpha = c.c_int()
        gl.glGetIntegerv(0x0D55, c.byref(alpha))
        renderer = gl.glGetString(0x1F01)
        if alpha.value < 8 or not renderer or renderer == b"GDI Generic":
            raise ValueError("离屏缓冲区不支持硬件 RGBA 渲染")
        for index in {key[0] for key, _ in vertices}:
            surface.upload_texture(index, images[index], wrap=0x812F)
        gl.glDisable(0x0BD0)  # 关闭抖动，保留贴图原始颜色。
        gl.glEnable(0x0DE1)
        gl.glAlphaFunc(0x0204, 0.5)
        gl.glTexEnvi(0x2300, 0x2200, 0x8570)
        gl.glViewport(0, 0, edge, edge)
        gl.glClearColor(0, 0, 0, 0)
        gl.glClear(0x4100)
        gl.glMatrixMode(0x1701)
        gl.glLoadIdentity()
        gl.glOrtho(0, edge, edge, 0, -depth, depth)
        gl.glMatrixMode(0x1700)
        gl.glLoadIdentity()
        gl.glTranslatef(0, 0, -center)
        for (index, light), faces in groupby(vertices, key=lambda face: face[0]):
            data = np.ascontiguousarray(np.vstack([face for _, face in faces]), dtype=np.float32)
            scale = 2 if light > 1 else 1
            gl.glTexEnvi(0x2300, 0x8573, scale)
            gl.glColor3f(light/scale, light/scale, light/scale)
            gl.glBindTexture(0x0DE1, surface.textures[index])
            gl.glInterleavedArrays(0x2A27, 0, data.ctypes.data)
            gl.glDrawArrays(0x0007, 0, len(data))
        image = surface.read_image(edge, edge)
        if gl.glGetError() or image.getbbox() is None:
            raise ValueError("离屏 OpenGL 未生成有效的模型图像")
        return image
