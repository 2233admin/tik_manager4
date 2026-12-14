"""Bounded, per-view movie read-ahead. The ordinary single-frame decoder is the fallback."""

from collections import OrderedDict

from tik_manager4.objects.shot_outputs import ffmpeg_tool
from tik_manager4.ui.Qt import QtCore


class MovieCache:
    """Decode a run with one FFmpeg seek instead of starting a process per frame."""

    LIMIT = 64 * 1024**2
    END = b"\x00\x00\x00\x00IEND\xaeB\x60\x82"

    def __init__(self, view):
        self.view = view
        self.proc = None
        self.frames = OrderedDict()
        self.size = 0
        self.buffer = bytearray()
        self.source = None

    def start(self, path, first, last, rate):
        self.stop()
        if first < 0 or last <= first:
            return
        try:
            stamp = path.stat().st_mtime_ns
            exe = ffmpeg_tool("ffmpeg")
        except OSError:
            return
        self.source = (path, stamp, rate)
        self.offset = first
        self.buffer.clear()
        args = [
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-protocol_whitelist",
            "file,pipe",
            "-ss",
            f"{first / rate:.8f}",
            "-threads",
            "2",
            "-i",
            str(path),
            "-an",
            "-sn",
            "-frames:v",
            str(min(240, last - first + 1)),
            "-vf",
            "scale=1600:900:force_original_aspect_ratio=decrease",
            "-threads",
            "2",
            "-compression_level",
            "1",
            "-vcodec",
            "png",
            "-f",
            "image2pipe",
            "pipe:1",
        ]
        proc = QtCore.QProcess(self.view)
        self.proc = proc
        proc.readyReadStandardOutput.connect(lambda: self.read(proc))
        proc.finished.connect(lambda *_: self.finish(proc))
        proc.errorOccurred.connect(lambda *_: self.finish(proc))
        QtCore.QTimer.singleShot(30000, lambda: self.expire(proc))
        proc.start(exe, args)

    def expire(self, proc):
        if self.proc is proc:
            self.stop()

    def read(self, proc):
        if self.proc is not proc:
            return
        self.buffer.extend(bytes(proc.readAllStandardOutput()))
        pos = self.buffer.find(self.END)
        while pos >= 0:
            stop = pos + len(self.END)
            data = bytes(self.buffer[:stop])
            del self.buffer[:stop]
            path, stamp, rate = self.source
            key = (path, stamp, self.offset, rate)
            self.offset += 1
            if key not in self.frames:
                self.frames[key] = data
                self.size += len(data)
            while self.size > self.LIMIT:
                self.size -= len(self.frames.popitem(last=False)[1])
            pos = self.buffer.find(self.END)
        if len(self.buffer) > 12 * 1024**2:
            self.stop()

    def finish(self, proc):
        if self.proc is proc:
            self.read(proc)
            self.proc = None
            proc.deleteLater()

    def stop(self):
        proc, self.proc = self.proc, None
        if proc is not None:
            if proc.state() != QtCore.QProcess.NotRunning:
                proc.kill()
                proc.waitForFinished(1500)
            proc.deleteLater()
        self.buffer.clear()

    def clear(self):
        self.stop()
        self.frames.clear()
        self.size = 0
