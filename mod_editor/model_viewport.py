"""实体静态模型的 OpenGL 交互视口。"""

import numpy as np
from PySide6.QtOpenGL import (QOpenGLBuffer, QOpenGLShader, QOpenGLShaderProgram, QOpenGLTexture,
                              QOpenGLVertexArrayObject)
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from bedrock_ui.qt_core import C, G, Widget
from bedrock_ui.theme import FIELD
from desktop_tools.blockbench.model_renderer import _camera, _quad_vertices, _quads, _texture_resolution


GL_COLOR_BUFFER_BIT = 0x4000
GL_DEPTH_BUFFER_BIT = 0x0100
GL_DEPTH_TEST = 0x0B71
GL_CULL_FACE = 0x0B44
GL_CW = 0x0900
GL_BLEND = 0x0BE2
GL_SRC_ALPHA = 0x0302
GL_ONE_MINUS_SRC_ALPHA = 0x0303
GL_FLOAT = 0x1406
GL_TRIANGLES = 0x0004

VERTEX = """#version 330 core
layout(location=0) in vec3 vertex;
layout(location=1) in vec2 uv;
layout(location=2) in vec3 normal;
uniform vec3 right_axis;
uniform vec3 down_axis;
uniform vec3 depth_axis;
uniform vec2 scale;
out vec2 tex_uv;
out float light;
void main() {
    vec3 projected = vec3(dot(vertex, right_axis), dot(vertex, down_axis), dot(vertex, depth_axis));
    vec3 view_normal = vec3(dot(normal, right_axis), dot(normal, down_axis), dot(normal, depth_axis));
    light = min(1.09, 0.68 + 0.42 * max(0.0, dot(view_normal, vec3(-0.38, -0.68, 0.63))));
    gl_Position = vec4(projected.x * scale.x, -projected.y * scale.y, -projected.z * 0.9, 1.0);
    tex_uv = uv;
}
"""

FRAGMENT = """#version 330 core
uniform sampler2D model_texture;
uniform bool transparent_pass;
in vec2 tex_uv;
in float light;
out vec4 result;
void main() {
    vec4 pixel = texture(model_texture, tex_uv);
    if (pixel.a <= 0.0 || (pixel.a < 1.0) != transparent_pass)
        discard;
    result = vec4(min(pixel.rgb * light, vec3(1.0)), pixel.a);
}
"""


def preview_mesh(geometry, texture):
    """复用静态渲染器的骨骼、面和 UV 规则，生成可上传一次的顶点。"""
    resolution = _texture_resolution(geometry, 0, texture)
    if not np.isfinite(resolution).all() or min(resolution) <= 0:
        raise ValueError("贴图尺寸无效")
    faces = []
    indices = [0, 1, 2, 1, 3, 2]
    for tri, uv, size, rotation, index, _ in _quads(geometry, np.eye(3), (), False, cull=False):
        if index != 0:
            raise ValueError(f"缺少索引为 {index} 的实体贴图")
        corners, coords = _quad_vertices(tri, uv, size, rotation, resolution)
        normal = np.cross(tri[1] - tri[0], tri[2] - tri[0])
        normal /= np.linalg.norm(normal)
        faces.append(np.column_stack((corners[indices], coords[indices], np.tile(normal, (6, 1)))))
    if not faces:
        raise ValueError("实体没有可预览的模型面")
    vertices = np.vstack(faces)
    positions = vertices[:, :3]
    positions -= (positions.min(axis=0) + positions.max(axis=0)) / 2
    radius = np.linalg.norm(positions, axis=1).max()
    if not np.isfinite(radius) or radius <= 0:
        raise ValueError("实体几何尺寸无效")
    positions /= radius
    centers = positions.reshape(-1, 6, 3).mean(axis=1)
    partial_alpha = any(texture.getchannel("A").histogram()[1:-1])
    return vertices.astype(np.float32).tobytes(), centers, partial_alpha


class ModelViewport(Widget, QOpenGLWidget):
    """保留 GPU 顶点和贴图，仅由相机角度与视口尺寸驱动重绘。"""

    failed = C.Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.initialize(parent, {})
        fmt = G.QSurfaceFormat()
        fmt.setVersion(3, 3)
        fmt.setProfile(G.QSurfaceFormat.CoreProfile)
        fmt.setDepthBufferSize(24)
        self.setFormat(fmt)
        self.functions = self.program = self.vao = self.buffer = self.texture = None
        self.mesh = None
        self.ready = False
        self.angle = (28, 14, 1.0)
        self.bind("<Destroy>", lambda _: self.release_resources(), add="+")

    def initializeGL(self):
        self.context().aboutToBeDestroyed.connect(self.release_resources)
        self.functions = self.context().functions()
        program = QOpenGLShaderProgram(self)
        if not (program.addShaderFromSourceCode(QOpenGLShader.Vertex, VERTEX)
                and program.addShaderFromSourceCode(QOpenGLShader.Fragment, FRAGMENT) and program.link()):
            self.failed.emit()
            return
        self.program = program
        gl = self.functions
        bg = G.QColor(FIELD)
        gl.glClearColor(bg.redF(), bg.greenF(), bg.blueF(), 1.0)
        gl.glEnable(GL_DEPTH_TEST)
        gl.glEnable(GL_CULL_FACE)
        gl.glFrontFace(GL_CW)
        gl.glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
        self.ready = True

    def set_model(self, mesh, image):
        self.mesh = mesh, image
        self.update()

    def set_camera(self, yaw, pitch, zoom):
        self.angle = yaw, pitch, zoom
        self.update()

    def upload(self):
        (vertices, _, _), image = self.mesh
        self.vao = QOpenGLVertexArrayObject(self)
        self.buffer = QOpenGLBuffer()
        if not self.vao.create() or not self.buffer.create():
            self.failed.emit()
            return False
        self.vao.bind()
        self.buffer.bind()
        self.buffer.allocate(vertices, len(vertices))
        for index, dimensions, offset in ((0, 3, 0), (1, 2, 12), (2, 3, 20)):
            self.program.enableAttributeArray(index)
            self.program.setAttributeBuffer(index, GL_FLOAT, offset, dimensions, 32)
        self.buffer.release()
        self.vao.release()
        image = G.QImage(image.tobytes(), image.width, image.height, image.width * 4, G.QImage.Format_RGBA8888)
        self.texture = QOpenGLTexture(image, QOpenGLTexture.DontGenerateMipMaps)
        if not self.texture.isCreated():
            self.failed.emit()
            return False
        self.texture.setMinMagFilters(QOpenGLTexture.Nearest, QOpenGLTexture.Nearest)
        self.texture.setWrapMode(QOpenGLTexture.ClampToEdge)
        return True

    def paintGL(self):
        if not self.ready:
            return
        gl = self.functions
        gl.glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
        if self.mesh is None:
            return
        if not self.program.bind():
            self.failed.emit()
            return
        if self.texture is None and not self.upload():
            self.ready = False
            self.program.release()
            return
        _, centers, partial_alpha = self.mesh[0]
        yaw, pitch, zoom = self.angle
        camera = _camera(yaw, pitch)
        for name, axis in zip(("right_axis", "down_axis", "depth_axis"), camera):
            self.program.setUniformValue(name, G.QVector3D(*axis))
        width, height = max(1, self.width()), max(1, self.height())
        scale = 0.88 * zoom * min(width, height)
        self.program.setUniformValue("scale", G.QVector2D(scale / width, scale / height))
        self.program.setUniformValue("model_texture", 0)
        self.texture.bind(0)
        self.vao.bind()
        self.program.setUniformValue("transparent_pass", 0)
        gl.glDrawArrays(GL_TRIANGLES, 0, 6 * len(centers))
        if partial_alpha:
            self.program.setUniformValue("transparent_pass", 1)
            gl.glEnable(GL_BLEND)
            gl.glDepthMask(False)
            for face in np.argsort(centers @ camera[2]):
                gl.glDrawArrays(GL_TRIANGLES, int(face) * 6, 6)
            gl.glDepthMask(True)
            gl.glDisable(GL_BLEND)
        self.vao.release()
        self.texture.release()
        self.program.release()

    def release_resources(self):
        if self.context() is None or not self.isValid():
            return
        self.makeCurrent()
        if self.texture is not None:
            self.texture.destroy()
        if self.buffer is not None:
            self.buffer.destroy()
        if self.vao is not None:
            self.vao.destroy()
        if self.program is not None:
            self.program.removeAllShaders()
        self.texture = self.buffer = self.vao = self.program = None
        self.ready = False
        self.doneCurrent()
