"通过 Qt 事件循环播放短时控件动画。"
from time import monotonic


class Motion:
    "按帧更新透明度、位移等属性，可中断并重新播放。"

    def __init__(self, widget):
        self.widget = widget
        self.job = None
        widget.bind("<Destroy>", self.cancel, add="+")

    def cancel(self, event=None):
        if self.job is not None:
            self.widget.after_cancel(self.job)
            self.job = None

    def play(self, duration, update, finished=None):
        self.cancel()
        began = monotonic()

        def frame():
            self.job = None
            amount = min(1.0, (monotonic() - began) / duration)
            update(1 - (1 - amount) ** 3)
            if amount < 1:
                self.job = self.widget.after(16, frame)
            elif finished is not None:
                finished()

        frame()


class PageTransition:
    "在固定内容区内滑入新页面，连续切换时只保留最新的转场。"

    def __init__(self, container):
        self.container = container
        self.motion = Motion(container)
        self.current = None

    def show(self, page, direction=1):
        outgoing = self.current
        if outgoing is page:
            return
        self.motion.cancel()
        if outgoing is not None:
            outgoing.place_forget()
        self.current = page
        distance = 0
        if outgoing is not None and self.container.winfo_ismapped():
            distance = 12 if direction > 0 else -12
        page.place(x=distance, y=0, relwidth=1, relheight=1)
        if distance:
            self.motion.play(0.17, lambda progress: page.place_configure(x=round(distance * (1 - progress))))
