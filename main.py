"""SPOTV AUDIO PLAYER — local BGM player for rehearsal."""
import os
import time
import logging
import sys
from pathlib import Path
from dataclasses import dataclass
import numpy as np
import soundfile as sf
from PySide6.QtCore import Qt, QUrl, QTimer, QDateTime, QThread, Signal, QMimeData, QSaveFile, QIODevice, QEvent, QObject
from PySide6.QtGui import QPainter, QColor, QDrag, QPixmap, QIcon, QPen
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QLineEdit, QTableWidget, QTableWidgetItem, QHeaderView, QFileDialog,
    QAbstractItemView, QButtonGroup, QFrame, QComboBox, QMessageBox, QMenu
)
from PySide6.QtMultimedia import QMediaPlayer, QAudioSink, QAudioFormat, QAudio, QMediaDevices


@dataclass(frozen=True)
class Track:
    path: Path
    seconds: float
    rate: int


def duration(seconds):
    minutes, seconds = divmod(max(0, int(seconds)), 60)
    return f"{minutes:02d}:{seconds:02d}"


AUDIO = (".mp3", ".wav")
PLAYLIST = (".m3u8", ".m3u")


def save_playlist(path, queue):
    # Keep duplicates and order. Relative paths allow moving a whole project.
    lines = ["#EXTM3U"]
    for track in queue:
        try:
            entry = os.path.relpath(track.path, path.parent)
            if entry.startswith("#"):
                entry = "." + os.sep + entry
        except ValueError:  # Windows drives differ
            entry = str(track.path)
        lines.append(entry.replace(os.sep, "/"))
    payload = ("\n".join(lines) + "\n").encode("utf-8")
    output = QSaveFile(str(path))
    if not output.open(QIODevice.WriteOnly) or output.write(payload) != len(payload) or not output.commit():
        raise OSError(output.errorString())


class Scanner(QThread):
    progress = Signal(int)

    def __init__(self, paths, target=None, replace=False):
        super().__init__()
        self.paths = paths
        self.target = target
        self.replace = replace
        self.tracks = []
        self.errors = []
        self.before = list(target.queue) if target and replace else None

    def candidates(self, path):
        if path.is_dir():
            for root, dirs, names in os.walk(path, onerror=lambda e: self.errors.append(str(e))):
                if self.isInterruptionRequested():
                    return
                dirs.sort()
                for name in sorted(names):
                    if name.lower().endswith(AUDIO):
                        yield Path(root) / name
        elif path.suffix.lower() in PLAYLIST:
            with path.open(encoding="utf-8-sig") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    if "://" in line or line.startswith(("//", "\\")):
                        self.errors.append("로컬 파일만 지원합니다. " + line)
                        continue
                    yield Path(os.path.abspath(path.parent / line))
        else:
            yield path

    def run(self):
        for source in self.paths:
            try:
                for path in self.candidates(source):
                    if self.isInterruptionRequested():
                        return
                    try:
                        if path.suffix.lower() not in AUDIO:
                            raise ValueError("MP3 또는 WAV 파일을 선택하세요.")
                        with path.open("rb") as stream:
                            info = sf.info(stream)
                        if info.frames <= 0 or info.samplerate <= 0:
                            raise ValueError("음원 길이를 확인할 수 없습니다.")
                        self.tracks.append(Track(path, info.duration, info.samplerate))
                        if len(self.tracks) % 50 == 0:
                            self.progress.emit(len(self.tracks))
                    except (OSError, ValueError, RuntimeError, TypeError, OverflowError) as exc:
                        self.errors.append(f"{path} — {exc}")
            except (OSError, ValueError, RuntimeError) as exc:
                self.errors.append(f"{source} — {exc}")


class Peaks(QThread):
    result = Signal(object)

    def __init__(self, track):
        super().__init__()
        self.track = track
        self.cancelled = False

    def run(self):
        peaks = []
        try:
            with self.track.path.open("rb") as stream, sf.SoundFile(stream) as source:
                block = max(1, (len(source) + 1199) // 1200)
                while True:
                    data = source.read(block * 32, dtype="float32", always_2d=True)
                    if not len(data):
                        break
                    if self.isInterruptionRequested():
                        return
                    if len(data) % block:
                        data = np.pad(data, ((0, block - len(data) % block), (0, 0)))
                    values = np.abs(data.reshape(-1, block * source.channels)).max(axis=1)
                    peaks.extend(np.clip(np.nan_to_num(values), 0, 1).tolist())
        except (OSError, RuntimeError, ValueError):
            peaks = []
        self.result.emit(peaks)


class Wave(QWidget):
    def __init__(self, color):
        super().__init__()
        self.color = QColor(color)
        self.peaks = []
        self.progress = 0
        self.setMinimumHeight(64)
        self.setMaximumHeight(108)

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#10161e"))
        w, h = self.width(), self.height()
        pos = int(w * self.progress)
        for i in range(1, 20):
            p.setPen(QColor("#25303b"))
            p.drawLine(w*i//20, 0, w*i//20, h)
        p.setPen(QColor("#43505c"))
        p.drawLine(0, h//2, w, h//2)
        if self.peaks:
            for x in range(w):
                v = int(self.peaks[x*len(self.peaks)//w] * h * .48)
                p.setPen(self.color.darker(230) if x < pos else self.color)
                p.drawLine(x, h//2-v, x, h//2+v)
        p.setPen(QColor("white"))
        p.drawLine(pos, 0, pos, h)


def row(layout):
    line = QHBoxLayout()
    line.setSpacing(8)
    layout.addLayout(line)
    return line


def label(layout, text, style="", stretch=0):
    widget = QLabel(text)
    widget.setStyleSheet(style)
    layout.addWidget(widget, stretch)
    return widget


def button(layout, text, callback, stretch=0):
    b = QPushButton(text)
    b.clicked.connect(callback)
    layout.addWidget(b, stretch)
    return b


class OutputPicker(QComboBox):
    def wheelEvent(self, event):
        # Accidental scrolling must not change an audio route.
        event.ignore()


class QueueTable(QTableWidget):
    moved = Signal(int, int)

    def __init__(self, *args):
        super().__init__(*args)
        self.origin = -1
        self.dragging = False
        self.marker = QFrame(self.viewport())
        self.marker.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.marker.hide()

    def mousePressEvent(self, event):
        self.dragging = False
        self.marker.hide()
        self.start = event.position().toPoint()
        self.origin = self.rowAt(self.start.y()) if event.button() == Qt.LeftButton else -1
        super().mousePressEvent(event)

    def insertion(self, y):
        if y < 0:
            return 0
        r = self.rowAt(y)
        if r < 0:
            return self.rowCount()
        return r + int(y >= self.rowViewportPosition(r) + self.rowHeight(r) / 2)

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        if self.origin < 0 or not (event.buttons() & Qt.LeftButton):
            return super().mouseMoveEvent(event)
        if not self.dragging and (pos - self.start).manhattanLength() < QApplication.startDragDistance():
            return
        self.dragging = True
        if not self.viewport().rect().contains(pos):
            self.marker.hide()
            return
        bar = self.verticalScrollBar()
        if pos.y() < 12:
            bar.setValue(bar.value() - 1)
        elif pos.y() > self.viewport().height() - 12:
            bar.setValue(bar.value() + 1)
        slot = self.insertion(pos.y())
        y = self.rowViewportPosition(slot) if slot < self.rowCount() else self.rowViewportPosition(slot-1) + self.rowHeight(slot-1)
        self.marker.setGeometry(0, max(0, y-2), self.viewport().width(), 3)
        self.marker.show()

    def mouseReleaseEvent(self, event):
        origin = self.origin
        self.origin = -1
        self.marker.hide()
        if not self.dragging:
            return super().mouseReleaseEvent(event)
        self.dragging = False
        # Finish the Qt selection gesture without loading another track.
        self.blockSignals(True)
        super().mouseReleaseEvent(event)
        self.blockSignals(False)
        pos = event.position().toPoint()
        if origin >= 0 and self.viewport().rect().contains(pos):
            slot = self.insertion(pos.y())
            self.moved.emit(origin, slot - int(origin < slot))


class LibraryTable(QTableWidget):
    def startDrag(self, actions):
        rows = sorted(index.row() for index in self.selectionModel().selectedRows())
        if not rows:
            return
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(self.item(r, 0).data(Qt.UserRole)) for r in rows])
        drag = QDrag(self)
        drag.setMimeData(data)
        drag.exec(Qt.CopyAction)


def table(layout, headers, widths, kind=QTableWidget):
    t = kind(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().hide()
    t.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    t.verticalHeader().setDefaultSectionSize(36)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setAlternatingRowColors(True)
    t.setShowGrid(False)
    for i, width in enumerate(widths):
        if width:
            t.setColumnWidth(i, width)
        else:
            t.horizontalHeader().setSectionResizeMode(i, QHeaderView.Stretch)
    layout.addWidget(t, 1)
    return t


def put(t, r, values, color=None):
    for c, text in enumerate(values):
        cell = QTableWidgetItem(text)
        cell.setToolTip(text)
        if color:
            cell.setForeground(QColor(color))
        t.setItem(r, c, cell)


class PcmPlayer(QObject):
    """Stream decoded samples directly to the selected device, one sink per deck."""
    positionChanged = Signal(int)
    playbackStateChanged = Signal()
    finished = Signal()
    failed = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.name = parent.name
        self.state = QMediaPlayer.StoppedState
        self.ms = 0
        self.file = self.raw = self.sink = self.writer = None
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(12)
        self.timer.timeout.connect(self.feed)

    def position(self):
        return self.ms

    def playbackState(self):
        return self.state

    def isPlaying(self):
        return self.state == QMediaPlayer.PlayingState

    def set_state(self, state):
        self.state = state
        self.playbackStateChanged.emit()

    def stop(self):
        self.timer.stop()
        if self.sink is not None:
            self.sink.reset()
            self.sink.deleteLater()
            self.sink = self.writer = None
        if self.file is not None:
            self.file.close()
            self.file = None
        if self.raw is not None:
            self.raw.close()
            self.raw = None
        self.ms = 0
        if self.state != QMediaPlayer.StoppedState:
            self.set_state(QMediaPlayer.StoppedState)
        self.positionChanged.emit(0)

    def pause(self):
        if self.isPlaying():
            self.timer.stop()
            self.sink.suspend()
            self.set_state(QMediaPlayer.PausedState)

    def choose_format(self, device):
        preferred = device.preferredFormat()
        for rate in dict.fromkeys([self.file.samplerate, preferred.sampleRate(), 48000, 44100]):
            for channels in (2, 1):
                for sample in (QAudioFormat.Float, QAudioFormat.Int16, QAudioFormat.Int32):
                    fmt = QAudioFormat()
                    fmt.setSampleRate(rate)
                    fmt.setChannelCount(channels)
                    fmt.setSampleFormat(sample)
                    if device.isFormatSupported(fmt):
                        return fmt
        raise RuntimeError("지원하는 모노 또는 스테레오 출력 형식이 없습니다.")

    def play(self, path, device):
        if self.state == QMediaPlayer.PausedState:
            self.sink.resume()
            self.last_move = time.monotonic()
            self.set_state(QMediaPlayer.PlayingState)
            self.timer.start()
            return
        self.stop()
        stage = "파일 열기"
        try:
            self.raw = path.open("rb")
            self.file = sf.SoundFile(self.raw)
            self.total = round(1000 * self.file.frames / self.file.samplerate)
            logging.info("%s open %s %dHz %dch -> %s", self.name, path.suffix,
                         self.file.samplerate, self.file.channels, device.description())
            stage = "출력 형식 선택"
            self.fmt = self.choose_format(device)
            self.rate = self.fmt.sampleRate()
            self.bpf = self.fmt.bytesPerFrame()
            self.frames = 0
            self.cached = None
            self.pending = b""
            self.eof = False
            self.written = 0
            self.next_log = 1
            self.last_processed = 0
            stage = "출력 장치 열기"
            self.sink = QAudioSink(device, self.fmt, self)
            self.sink.setBufferSize(self.rate * self.bpf // 5)
            self.writer = self.sink.start()
            if self.writer is None or self.sink.state() == QAudio.StoppedState:
                raise RuntimeError(self.sink.error().name)
            logging.info("%s sink %dHz %dch %s buffer=%d", self.name, self.rate,
                         self.fmt.channelCount(), self.fmt.sampleFormat().name, self.sink.bufferSize())
            self.last_move = time.monotonic()
            self.set_state(QMediaPlayer.PlayingState)
            self.timer.start()
            self.feed()
        except Exception as exc:
            self.fail(f"{stage} 실패 · {exc}")

    def decode(self):
        # Keep one sample across blocks if a device requires a different rate.
        data = self.file.read(4096, dtype="float32", always_2d=True)
        start = self.frames
        self.frames += len(data)
        self.eof = len(data) < 4096
        if self.rate != self.file.samplerate:
            if self.cached is not None:
                data = np.vstack((self.cached, data))
                start -= 1
            self.cached = data[-1:]
            if len(data):
                limit = self.frames if self.eof else self.frames - 1
                rate = self.file.samplerate
                first = (start * self.rate + rate - 1) // rate
                last = (limit * self.rate + rate - 1) // rate
                x = np.arange(first, last) * rate / self.rate - start
                axis = np.arange(len(data))
                data = np.column_stack([np.interp(x, axis, c) for c in data.T])
        if self.fmt.channelCount() == 1:
            data = data.mean(axis=1)
        elif data.shape[1] == 1:
            data = np.repeat(data, 2, axis=1)
        else:
            data = data[:, :2]
        data = np.clip(np.nan_to_num(data), -1, 1)
        if self.fmt.sampleFormat() == QAudioFormat.Int16:
            return (data * 32767).astype("int16").tobytes()
        if self.fmt.sampleFormat() == QAudioFormat.Int32:
            return (data.astype("float64") * 2147483647).astype("int32").tobytes()
        return data.astype("float32", copy=False).tobytes()

    def fail(self, message):
        logging.error("%s %s", self.name, message)
        self.stop()
        self.failed.emit(message)

    def feed(self):
        if not self.isPlaying():
            return
        stage = "출력 상태"
        try:
            sink = self.sink
            if sink.state() == QAudio.StoppedState or sink.error() in (QAudio.IOError, QAudio.OpenError, QAudio.FatalError):
                raise RuntimeError(sink.error().name)
            for _ in range(8):
                space = sink.bytesFree()
                if space < self.bpf:
                    break
                if not self.pending and not self.eof:
                    stage = "음원 디코딩"
                    self.pending = self.decode()
                if not self.pending:
                    break
                stage = "장치에 오디오 쓰기"
                count = self.writer.write(self.pending[:space - space % self.bpf])
                if count < 0:
                    raise RuntimeError(self.writer.errorString())
                if not count:
                    break
                self.pending = self.pending[count:]
                self.written += count
                self.last_move = time.monotonic()
            stage = "장치 버퍼 처리"
            processed = sink.processedUSecs()
            if processed > self.last_processed:
                self.last_move = time.monotonic()
                self.last_processed = processed
            queued = max(0, sink.bufferSize() - sink.bytesFree())
            drained = max(0, self.written - queued)
            played = max(drained * 1000 // (self.bpf * self.rate), processed // 1000)
            if played >= self.ms + 40:
                self.ms = min(self.total, played)
                self.positionChanged.emit(self.ms)
            if self.ms >= self.next_log:
                logging.info("%s %s position=%dms sent=%d bytes queued=%d error=%s",
                             self.name, sink.state().name, self.ms, self.written, queued, sink.error().name)
                self.next_log = 1000 if self.ms < 1000 else (4000 if self.ms < 4000 else self.ms + 30000)
            if self.eof and not self.pending and sink.state() == QAudio.IdleState:
                if not self.written:
                    raise RuntimeError("디코딩된 오디오가 없습니다.")
                logging.info("%s finished bytes=%d", self.name, self.written)
                self.stop()
                self.finished.emit()
            elif time.monotonic() - self.last_move > 6:
                raise RuntimeError(f"{sink.state().name} / {sink.error().name} / {self.written} bytes")
        except Exception as exc:
            self.fail(f"{stage} 실패 · {exc}")


class Deck(QFrame):
    request_load = Signal()
    request_tracks = Signal()
    notice = Signal(str)

    def __init__(self, name, color):
        super().__init__()
        self.name = name
        self.queue = []
        self.current = -1
        self.worker = None
        self.color = color
        self.player = PcmPlayer(self)
        self.output = None
        self.output_id = None
        self.selected = False
        self.setFocusPolicy(Qt.ClickFocus)
        self.setObjectName("deck")
        self.setStyleSheet(f"""
            QFrame#deck {{background:#1b232e;border:none;}}
            QPushButton:checked, QPushButton#play {{background:{color}; color:#101720;}}
        """)
        box = QVBoxLayout(self)
        box.setContentsMargins(15, 15, 15, 15)
        box.setSpacing(9)
        audio = row(box)
        self.keyboard = label(audio, "")
        self.keyboard.setFixedSize(162, 38)
        self.keyboard.setAlignment(Qt.AlignCenter)
        label(audio, "오디오 출력", "color:#afbed1")
        self.outputs = OutputPicker()
        self.outputs.setMinimumContentsLength(10)
        self.outputs.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.outputs.setFocusPolicy(Qt.ClickFocus)
        audio.addWidget(self.outputs, 1)
        self.outputs.currentIndexChanged.connect(self.change_output)
        button(audio, "새로고침", self.refresh_outputs)
        self.refresh_outputs()
        top = row(box)
        label(top, " DECK "+name+" ", f"font:bold 20px Arial;color:{color}")
        self.status = label(top, "대기", "color:#adbacd;font-weight:bold")
        self.title = label(top, "목록에 곡을 추가하세요", "font-size:21px;font-weight:bold", 1)
        self.title.setMinimumWidth(0)
        self.title.setTextFormat(Qt.PlainText)
        self.title.setSizePolicy(self.title.sizePolicy().Policy.Ignored, self.title.sizePolicy().Policy.Preferred)
        self.elapsed = label(top, "00:00", "font:22px Consolas, monospace")
        label(top, "남은 시간", "color:#a8b7ca")
        self.left = label(top, "00:00", f"color:{color};font:bold 40px Consolas, monospace")
        self.wave = Wave(color)
        box.addWidget(self.wave, 1)
        controls = row(box)
        button(controls, "▶  재생", self.play, 1).setObjectName("play")
        button(controls, "Ⅱ  일시정지", self.pause, 1)
        button(controls, "■  정지", self.stop, 1)
        controls.addSpacing(10)
        label(controls, "곡 종료 시", "color:#adbacd")
        self.modes = QButtonGroup(self)
        for i, text in enumerate(["한 곡 반복", "곡 끝 정지", "다음 곡"]):
            b = QPushButton(text)
            b.setCheckable(True)
            self.modes.addButton(b, i)
            controls.addWidget(b, 1)
        self.modes.button(1).setChecked(True)
        line = row(box)
        self.count = label(line, "재생 목록   0곡", "font-weight:bold", 1)
        button(line, "새 목록", self.clear_queue)
        button(line, "불러오기", self.request_load.emit)
        button(line, "목록 저장", self.save)
        button(line, "↑  위로", lambda: self.move_item(-1))
        button(line, "↓  아래로", lambda: self.move_item(1))
        button(line, "제거", self.remove)
        self.listing = table(box, ["번호", "상태", "파일명", "형식", "길이"], [65,110,0,84,90], QueueTable)
        self.listing.moved.connect(self.reorder)
        self.listing.marker.setStyleSheet("background:" + color)
        box.setStretchFactor(self.listing, 4)
        self.listing.cellClicked.connect(self.select)
        self.player.positionChanged.connect(self.update_time)
        self.player.playbackStateChanged.connect(self.refresh)
        self.player.finished.connect(self.track_finished)
        self.player.failed.connect(self.error)

    def set_selected(self, selected):
        self.selected = selected
        if selected:
            self.keyboard.setText(f"●  DECK {self.name}   선택됨")
            self.keyboard.setStyleSheet(f"background:{self.color};color:#09131b;font-weight:bold;border-radius:4px")
        else:
            self.keyboard.setText(f"DECK {self.name}")
            self.keyboard.setStyleSheet("color:#acbccd;border:1px solid #425062;border-radius:4px;font-weight:bold")
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        bounds = self.rect().adjusted(4, 4, -5, -5)
        if self.selected:
            glow = QColor(self.color)
            for width, alpha in [(20, 20), (14, 38), (9, 68), (6, 140), (4, 255)]:
                glow.setAlpha(alpha)
                painter.setPen(QPen(glow, width))
                painter.drawRoundedRect(bounds, 6, 6)
            painter.setPen(QPen(QColor("#fff8da" if self.name == "A" else "#d5ffff"), 1))
        else:
            painter.setPen(QPen(QColor("#394758"), 1))
        painter.drawRoundedRect(bounds, 6, 6)
        painter.end()

    def refresh_outputs(self):
        devices = QMediaDevices.audioOutputs()
        logging.info("%s outputs %s", self.name, [d.description() for d in devices])
        default_id = bytes(QMediaDevices.defaultAudioOutput().id())
        self.outputs.blockSignals(True)
        self.outputs.clear()
        self.devices = {}
        for device in devices:
            key = bytes(device.id())
            self.devices[key] = device
            text = device.description() + ("  (기본)" if key == default_id else "")
            self.outputs.addItem(text, key)
        if self.output_id is None and devices:
            self.output_id = default_id if default_id in self.devices else next(iter(self.devices))
        if self.output_id not in self.devices:
            self.outputs.insertItem(0, "장치 연결 끊김 · 다시 선택" if devices else "출력 장치 없음", None)
            self.outputs.setCurrentIndex(0)
        else:
            self.outputs.setCurrentIndex(list(self.devices).index(self.output_id))
        self.outputs.blockSignals(False)
        self.change_output()

    def change_output(self):
        key = self.outputs.currentData()
        device = self.devices.get(key)
        if device is None:
            if self.output:
                self.stop()
                self.output = None
            self.notice.emit(f"{self.name} 덱의 오디오 출력 장치를 연결하고 선택하세요.")
            return
        self.outputs.setToolTip(self.outputs.currentText())
        self.output = device
        if self.output_id == key:
            return
        self.output_id = key
        self.notice.emit(f"{self.name} 덱 출력 · {device.description()}")

    def can_replace(self):
        if self.player.playbackState() != QMediaPlayer.StoppedState:
            self.notice.emit(f"{self.name} 덱을 정지한 뒤 목록을 교체하세요.")
            return False
        return True

    def confirm_replace(self):
        if not self.can_replace():
            return False
        if not self.queue:
            return True
        answer = QMessageBox.question(self, "목록 교체",
            f"{self.name} 덱의 현재 목록을 교체할까요? 저장하지 않은 변경 사항은 사라집니다.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        return answer == QMessageBox.Yes and self.can_replace()

    def clear_queue(self):
        if not self.confirm_replace():
            return
        self.current = -1
        self.queue.clear()
        self.player.stop()
        self.title.setText("목록에 곡을 추가하세요")
        self.title.setToolTip("")
        self.wave.peaks = []
        self.update_time(0)
        self.refresh()

    def save(self):
        if not self.queue:
            self.notice.emit("저장할 곡을 먼저 추가하세요.")
            return
        filename, _ = QFileDialog.getSaveFileName(self, "재생 목록 저장",
            f"Deck_{self.name}.m3u8", "재생 목록 (*.m3u8)")
        if not filename:
            return
        path = Path(filename)
        if path.suffix.lower() != ".m3u8":
            path = Path(filename + ".m3u8")
            if path.exists() and QMessageBox.question(self, "목록 저장", f"{path} 파일을 덮어쓸까요?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        try:
            save_playlist(path, self.queue)
            self.notice.emit(f"{self.name} 덱 {len(self.queue)}곡 저장 완료 · {path}")
        except OSError as exc:
            QMessageBox.warning(self, "저장 실패", str(exc))

    def add(self, track):
        self.extend([track])

    def extend(self, tracks, replace=False):
        if replace:
            self.queue = list(tracks)
            self.listing.clearSelection()
            self.listing.setCurrentCell(-1, -1)
        else:
            self.queue.extend(tracks)
        if replace or self.current == -1:
            self.load(0)
            self.listing.scrollToTop()
        else:
            self.refresh()

    def move_selection(self, step):
        if not self.queue:
            return
        # The highlighted track can differ from the one still playing.
        rows = self.listing.selectionModel().selectedRows()
        origin = rows[0].row() if rows else self.current
        target = min(len(self.queue) - 1, max(0, origin + step))
        self.listing.selectRow(target)
        self.select(target, 0)
        self.listing.scrollToItem(self.listing.item(target, 2), QAbstractItemView.EnsureVisible)

    def select(self, index, column):
        if self.player.isPlaying() or self.player.playbackState() == QMediaPlayer.PausedState:
            return
        if index != self.current:
            self.load(index)

    def load(self, index):
        self.current = index
        track = self.queue[index]
        self.title.setText(track.path.stem)
        self.title.setToolTip(str(track.path))
        self.status.setToolTip("")
        self.player.stop()
        self.update_time(0)
        self.wave.peaks = []
        self.start_wave()
        self.refresh()
        self.listing.selectRow(index)

    def start_wave(self):
        if self.worker and self.worker.isRunning():
            self.worker.cancelled = True
            self.worker.requestInterruption()
            return
        self.worker = Peaks(self.queue[self.current])
        self.worker.result.connect(self.display_wave)
        self.worker.finished.connect(self.wave_done)
        self.worker.start()

    def display_wave(self, values):
        if self.sender() == self.worker and self.current >= 0 and self.worker.track == self.queue[self.current]:
            self.wave.peaks = values
            self.wave.update()

    def wave_done(self):
        if self.sender() == self.worker and self.current >= 0 and (
                self.worker.track != self.queue[self.current] or not self.wave.peaks and self.worker.cancelled):
            self.start_wave()

    def play(self):
        """Manual Play and Enter always start the highlighted row from zero."""
        if self.current < 0:
            self.request_tracks.emit()
        if self.current < 0:
            self.notice.emit(f"{self.name} 덱에 곡이 없습니다. 상단에서 곡을 선택하거나 덱에 음원을 넣어 주세요.")
            return
        rows = self.listing.selectionModel().selectedRows()
        index = rows[0].row() if rows else self.current
        self.start_track(index)

    def start_track(self, index, resume=False):
        if not self.output or self.output.isNull() or bytes(self.output.id()) != self.output_id:
            self.notice.emit(f"{self.name} 덱의 출력 장치를 확인하고 새로고침하세요.")
            self.status.setText("출력 확인")
            return
        path = self.queue[index].path
        if not resume and not path.is_file():
            logging.error("%s missing file", self.name)
            self.notice.emit(f"{self.name} 덱 · 파일을 찾을 수 없습니다. {path}")
            return
        if index != self.current:
            self.load(index)
        elif not resume:
            self.player.stop()
            self.listing.selectRow(index)
        self.status.setToolTip("")
        self.notice.emit(f"{self.name} 덱 · {path.name} → {self.outputs.currentText()}")
        self.player.play(path, self.output)

    def pause(self):
        if self.player.isPlaying():
            self.player.pause()
        else:
            self.notice.emit(f"{self.name} 덱은 현재 재생 중이 아닙니다.")

    def stop(self):
        self.player.stop()
        self.update_time(0)
        self.refresh()

    def track_finished(self):
        mode = self.modes.checkedId()
        if mode == 0:
            self.start_track(self.current)
        elif mode == 2 and self.current + 1 < len(self.queue):
            self.start_track(self.current + 1)

    def error(self, message):
        self.notice.emit(f"{self.name} 덱 재생 오류 · {message}  |  playback.log 확인")
        self.status.setText("재생 오류")
        self.status.setToolTip(message)

    def update_time(self, ms):
        total = self.queue[self.current].seconds if self.current >= 0 else 0
        remain = max(0, total - ms/1000)
        self.elapsed.setText(duration(ms/1000))
        self.left.setText(duration(np.ceil(remain)))
        color = "#ff696c" if remain <= 10 and self.player.isPlaying() else self.color
        self.left.setStyleSheet(f"color:{color};font:bold 40px Consolas, monospace")
        self.wave.progress = min(1, ms/1000/total) if total else 0
        self.wave.update()

    def refresh(self):
        self.outputs.setEnabled(self.player.playbackState() == QMediaPlayer.StoppedState)
        status = {QMediaPlayer.PlayingState:"재생 중", QMediaPlayer.PausedState:"일시정지",
                  QMediaPlayer.StoppedState:"대기"}[self.player.playbackState()]
        self.status.setText(status)
        self.status.setStyleSheet(f"color:{self.color};font-weight:bold")
        self.count.setText(f"재생 목록    {len(self.queue)}곡")
        self.listing.setRowCount(len(self.queue))
        for i, t in enumerate(self.queue):
            active = i == self.current
            put(self.listing, i, [f"{i+1:02}", status if active else "", t.path.stem,
                                  t.path.suffix[1:].upper(), duration(t.seconds)], self.color if active else None)

    def move_item(self, step):
        i = self.listing.currentRow()
        self.reorder(i, i + step)

    def reorder(self, i, j):
        if not (0 <= i < len(self.queue) and 0 <= j < len(self.queue)) or i == j:
            return
        self.queue.insert(j, self.queue.pop(i))
        if self.current == i:
            self.current = j
        elif i < self.current <= j:
            self.current -= 1
        elif j <= self.current < i:
            self.current += 1
        self.refresh()
        self.listing.selectRow(j)

    def remove(self):
        i = self.listing.currentRow()
        if i < 0:
            self.notice.emit("제거할 곡을 선택하세요.")
            return
        if i == self.current and self.player.playbackState() != QMediaPlayer.StoppedState:
            self.notice.emit("현재 곡을 제거하려면 먼저 정지하세요.")
            return
        del self.queue[i]
        if i < self.current:
            self.current -= 1
        elif i == self.current:
            if self.queue:
                self.load(min(i, len(self.queue)-1))
                return
            self.current = -1
            self.player.stop()
            self.title.setText("목록에 곡을 추가하세요")
            self.wave.peaks = []
            self.update_time(0)
        self.refresh()
        if self.current >= 0:
            self.listing.selectRow(self.current)


class Studio(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("SPOTV AUDIO PLAYER   ·   0.7 테스트 버전")
        self.resize(1600, 920)
        self.tracks = []
        self.scan = None
        self.pending = []
        self.shown = []
        self.setAcceptDrops(True)
        root = QVBoxLayout(self)
        root.setSpacing(10)
        top = row(root)
        logo = QPixmap(str(Path(__file__).with_name("logo.png")))
        if not logo.isNull():
            self.setWindowIcon(QIcon(logo))
            self.logo = label(top, "")
            self.logo.setPixmap(logo.scaledToHeight(40, Qt.SmoothTransformation))
            self.logo.setAccessibleName("KBJ")
        label(top, "SPOTV AUDIO PLAYER", "font:bold 25px Arial;color:#f2f6ff", 1)
        self.keys = label(top, "")
        self.keys.setAlignment(Qt.AlignCenter)
        self.keys.setFixedSize(170, 38)
        label(top, "  Tab  덱 전환    ·    ↑↓  곡 선택    ·    Enter  처음부터 재생    ·    Space  일시정지·재개     ",
              "color:#c4d2e4;font-weight:bold")
        self.clock = label(top, "", "font:bold 28px Consolas, monospace")
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(500)
        self.tick()
        bar = row(root)
        self.open = button(bar, "폴더 열기", self.choose)
        button(bar, "파일 열기", self.choose_files)
        self.folder = label(bar, "MP3 · WAV 파일이나 폴더를 끌어 놓으세요", "color:#afbed1", 1)
        self.folder.setMinimumWidth(50)
        self.folder.setTextFormat(Qt.PlainText)
        self.folder.setSizePolicy(self.folder.sizePolicy().Policy.Ignored, self.folder.sizePolicy().Policy.Preferred)
        self.total = label(bar, "0곡   ", "color:#afbed1")
        self.find = QLineEdit()
        self.find.setPlaceholderText("파일명 검색")
        self.find.setClearButtonEnabled(True)
        self.find.setFixedWidth(210)
        self.find.setAcceptDrops(False)
        bar.addWidget(self.find)
        self.fmt = QComboBox()
        self.fmt.addItems(["전체 형식","WAV","MP3"])
        bar.addWidget(self.fmt)
        for i, color in enumerate(["#ffb753","#4cdeca"]):
            b = button(bar, f"+  {'AB'[i]} 덱에 추가", lambda checked=False, n=i:self.add(n))
            b.setStyleSheet(f"color:{color};border:1px solid {color}")
        self.library = table(root, ["번호","음원 파일명","폴더","형식","샘플레이트","길이"], [80,0,260,100,135,100], LibraryTable)
        self.library.setContextMenuPolicy(Qt.CustomContextMenu)
        self.library.customContextMenuRequested.connect(self.library_menu)
        self.library.setDragEnabled(True)
        self.library.setDragDropMode(QAbstractItemView.DragOnly)
        self.library.setSelectionMode(QAbstractItemView.ExtendedSelection)
        root.setStretchFactor(self.library, 4)
        self.find.textChanged.connect(self.filter)
        self.fmt.currentIndexChanged.connect(self.filter)
        panels = row(root)
        root.setStretchFactor(panels, 7)
        self.decks = [Deck("A","#ffb753"), Deck("B","#4cdeca")]
        for deck in self.decks:
            panels.addWidget(deck, 1)
            deck.request_load.connect(lambda d=deck: self.choose_playlist(d))
        self.message = label(root, "파일 또는 폴더를 위쪽에 놓으면 음원 목록에, 덱에 놓으면 해당 재생 목록에 추가됩니다.", "color:#b9cde5;font-size:15px")
        self.message.setTextFormat(Qt.PlainText)
        self.message.setSizePolicy(self.folder.sizePolicy())
        for deck in self.decks:
            deck.notice.connect(self.notify)
            deck.request_tracks.connect(lambda d=deck: self.add(self.decks.index(d)))
        self.media_devices = QMediaDevices(self)
        for deck in self.decks:
            self.media_devices.audioOutputsChanged.connect(deck.refresh_outputs)
        self.activate(self.decks[0])
        QApplication.instance().installEventFilter(self)

    def activate(self, deck):
        self.active = deck
        self.keys.setText(f"선택 덱    /    DECK {deck.name}")
        self.keys.setStyleSheet(f"font-weight:bold;color:{deck.color};background:#101922;"
                                f"border:2px solid {deck.color};border-radius:5px")
        for d in self.decks:
            d.set_selected(d is deck)

    def eventFilter(self, obj, event):
        if not isinstance(obj, QWidget) or obj.window() != self:
            return False
        typ = event.type()
        if typ == QEvent.MouseButtonPress:
            for deck in self.decks:
                if obj == deck or deck.isAncestorOf(obj):
                    if self.active != deck:
                        self.activate(deck)
                    if isinstance(QApplication.focusWidget(), (QLineEdit, LibraryTable)):
                        deck.setFocus(Qt.MouseFocusReason)
                    break
        if typ != QEvent.KeyPress or event.modifiers() not in (Qt.NoModifier, Qt.KeypadModifier):
            return False
        if QApplication.activePopupWidget() or QApplication.activeModalWidget():
            return False
        if event.key() == Qt.Key_Tab:
            if not event.isAutoRepeat():
                other = self.decks[1] if self.active is self.decks[0] else self.decks[0]
                self.activate(other)
                other.setFocus(Qt.ShortcutFocusReason)
            return True
        if isinstance(obj, QLineEdit):
            return False
        if event.key() in (Qt.Key_Up, Qt.Key_Down):
            if obj is self.library or obj is self.fmt:
                return False
            self.active.move_selection(-1 if event.key() == Qt.Key_Up else 1)
            return True
        if event.key() not in (Qt.Key_Space, Qt.Key_Enter, Qt.Key_Return):
            return False
        if not event.isAutoRepeat():
            deck = self.active
            if event.key() == Qt.Key_Space and deck.player.isPlaying():
                deck.pause()
            elif event.key() == Qt.Key_Space and deck.player.playbackState() == QMediaPlayer.PausedState:
                deck.start_track(deck.current, resume=True)
            else:
                deck.play()
        return True

    def notify(self, text):
        self.message.setText(text)
        self.message.setToolTip(text)

    def tick(self):
        self.clock.setText(QDateTime.currentDateTime().toString("HH:mm:ss"))

    def choose(self):
        dialog = QFileDialog(self, "음원 폴더 선택 · 파일을 직접 선택하려면 ‘파일 열기’를 사용하세요")
        dialog.setOption(QFileDialog.DontUseNativeDialog, True)
        dialog.setFileMode(QFileDialog.Directory)
        dialog.setOption(QFileDialog.ShowDirsOnly, False)
        dialog.setLabelText(QFileDialog.LookIn, "위치")
        dialog.setLabelText(QFileDialog.FileName, "폴더")
        dialog.setLabelText(QFileDialog.FileType, "유형")
        dialog.setLabelText(QFileDialog.Accept, "폴더 선택")
        dialog.setLabelText(QFileDialog.Reject, "취소")
        dialog.resize(850, 520)
        if dialog.exec() and dialog.selectedFiles():
            self.scan_folder(dialog.selectedFiles()[0])
        dialog.deleteLater()

    def choose_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "음원 파일 선택", "",
            "음원 (*.mp3 *.wav *.MP3 *.WAV);;모든 파일 (*)")
        if paths:
            self.import_paths(paths)

    def choose_playlist(self, deck):
        if not deck.can_replace():
            return
        path, _ = QFileDialog.getOpenFileName(self, f"{deck.name} 덱 재생 목록 불러오기",
                                             "", "재생 목록 (*.m3u8 *.m3u)")
        if path:
            self.import_paths([path], deck, True)

    def dragEnterEvent(self, event):
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.setDropAction(Qt.CopyAction)
            event.accept()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if not paths:
            return
        deck = next((d for d in self.decks if d.geometry().contains(event.position().toPoint())), None)
        event.setDropAction(Qt.CopyAction)
        event.accept()
        if deck:
            self.activate(deck)
        self.import_paths(paths, deck)

    def scan_folder(self, path):
        self.import_paths([path], replace=True)

    def import_paths(self, paths, deck=None, replace=False):
        self.pending.append(Scanner([Path(p).absolute() for p in paths], deck, replace))
        if self.scan is None:
            self.next_scan()

    def next_scan(self):
        if not self.pending:
            return
        self.scan = self.pending.pop(0)
        self.notify("음원을 읽고 있습니다…")
        self.scan.progress.connect(lambda n: self.notify(f"음원을 읽고 있습니다… {n}곡"))
        self.scan.finished.connect(self.populate)
        self.scan.start()

    def populate(self):
        job = self.scan
        tracks = job.tracks
        deck = job.target
        if not tracks:
            self.notify("가져올 수 있는 MP3·WAV가 없습니다. 기존 목록은 유지됩니다.")
        elif deck is not None:
            if job.replace and job.errors:
                self.notify("일부 곡을 읽지 못해 기존 목록을 유지했습니다. 읽을 수 있는 곡만 추가하려면 목록 파일을 덱에 끌어 놓으세요.")
            elif job.replace and (job.before != deck.queue or not deck.confirm_replace()):
                self.notify("재생 목록을 교체하지 않았습니다. 덱을 정지한 상태에서 다시 시도하세요.")
            else:
                deck.extend(tracks, job.replace)
                self.notify(f"{deck.name} 덱에 {len(tracks)}곡을 불러왔습니다.")
        else:
            self.find.blockSignals(True)
            self.fmt.blockSignals(True)
            self.find.clear()
            self.fmt.setCurrentIndex(0)
            self.find.blockSignals(False)
            self.fmt.blockSignals(False)
            base = [] if job.replace else self.tracks
            self.tracks = list({t.path: t for t in base + tracks}.values())
            name = str(job.paths[0]) if job.replace else "선택한 파일 및 폴더"
            self.folder.setText(name)
            self.folder.setToolTip(name)
            self.filter()
            self.notify(f"음원 목록에 {len(self.tracks)}곡이 있습니다. 원하는 곡을 A 또는 B 덱에 끌어 놓으세요.")
        if job.errors:
            warning = QMessageBox(self)
            warning.setWindowTitle("가져오기 결과")
            warning.setTextFormat(Qt.PlainText)
            warning.setText(f"{len(job.errors)}개 항목을 읽지 못했습니다. 파일 위치와 형식을 확인하세요.")
            detail = "기존 목록을 유지했습니다.\n" if deck and job.replace else ""
            warning.setInformativeText(detail + job.errors[0][:250])
            warning.setDetailedText("\n".join(job.errors[:100]))
            warning.setAttribute(Qt.WA_DeleteOnClose)
            warning.show()
        self.scan = None
        self.next_scan()

    def library_menu(self, pos):
        row = self.library.rowAt(pos.y())
        if row < 0:
            return
        if not self.library.selectionModel().isRowSelected(row):
            self.library.clearSelection()
            self.library.selectRow(row)
        # Capture paths before opening the menu. A scan may finish while it is open.
        paths = {self.shown[r.row()].path for r in self.library.selectionModel().selectedRows()}
        menu = QMenu(self.library)
        action = menu.addAction(f"음원 목록에서 삭제 ({len(paths)}곡)")
        action.triggered.connect(lambda: self.remove_from_library(paths))
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.library.viewport().mapToGlobal(pos))

    def remove_from_library(self, paths):
        before = len(self.tracks)
        self.tracks = [track for track in self.tracks if track.path not in paths]
        self.filter()
        self.notify(f"상단 음원 목록에서 {before - len(self.tracks)}곡 삭제 · 원본 파일과 두 덱의 재생 목록은 유지됩니다.")

    def filter(self):
        fmt = self.fmt.currentText().lower()
        self.shown = [t for t in self.tracks if self.find.text().casefold() in t.path.stem.casefold()
                      and (not self.fmt.currentIndex() or t.path.suffix.lower() == "." + fmt)]
        self.library.setRowCount(0)
        self.library.setRowCount(len(self.shown))
        for i, t in enumerate(self.shown):
            put(self.library, i, [f"{i+1:03}", t.path.stem, t.path.parent.name,
                                  t.path.suffix[1:].upper(), f"{t.rate/1000:g} kHz", duration(t.seconds)])
            self.library.item(i, 0).setData(Qt.UserRole, str(t.path))
        self.total.setText(f"{len(self.shown)}곡")

    def add(self, index):
        self.activate(self.decks[index])
        rows = sorted(r.row() for r in self.library.selectionModel().selectedRows())
        if rows:
            self.decks[index].extend([self.shown[i] for i in rows])
        else:
            self.notify("상단 음원 목록에서 추가할 곡을 선택하세요.")

    def closeEvent(self, event):
        QApplication.instance().removeEventFilter(self)
        for deck in self.decks:
            deck.stop()
        for worker in [self.scan] + [d.worker for d in self.decks]:
            if worker:
                worker.requestInterruption()
                worker.wait()
        super().closeEvent(event)


STYLE = """
QWidget {color:#e2e9f4; font: 16px 'Malgun Gothic','Noto Sans CJK KR';}
Studio, QFileDialog, QMessageBox {background:#10151d;}
QFileDialog QAbstractItemView, QMessageBox QTextEdit {
    background:#19222d;color:#edf4ff;selection-background-color:#37557e;selection-color:white;
}
QFileDialog QAbstractItemView:disabled {color:#abbdd0;}
QMenu {background:#1b232e;border:1px solid #50627b;}
QMenu::item {padding:9px 18px;}
QMenu::item:selected {background:#314f76;}
QLabel {background:transparent;}
QPushButton,QComboBox,QLineEdit {background:#293442;border:1px solid #414f60;
    border-radius:4px;min-height:38px;padding:0 13px;font-weight:bold;}
QPushButton:hover {background:#405167;}
QPushButton:pressed {border:2px solid white;}
QLineEdit {background:#121923;}
QTableWidget {background:#171e27;alternate-background-color:#1d2632; border:1px solid #354050;
    selection-background-color:#314f76;selection-color:white;}
QTableWidget::item {padding-left:9px;}
QHeaderView::section {background:#27313f;color:#acbed3;border:0;padding:6px 10px;font-weight:bold;}
QScrollBar:vertical {background:#131a23;width:12px;}
QScrollBar::handle:vertical {background:#46556a;min-height:20px;}
QComboBox QAbstractItemView {background:#27313f;}
QComboBox:disabled {color:#b6c3ce;background:#1b232e;}
"""

if __name__ == "__main__":
    log_path = Path(__file__).with_name("playback.log")
    try:
        logging.basicConfig(filename=log_path, filemode="w", level=logging.INFO,
                            encoding="utf-8", format="%(asctime)s %(message)s")
    except OSError:
        logging.basicConfig(level=logging.INFO)
    logging.info("SPOTV AUDIO PLAYER 0.7 | %s | Python %s | soundfile %s", sys.platform, sys.version, sf.__version__)
    app = QApplication(sys.argv)
    app.setApplicationName("SPOTV AUDIO PLAYER")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    studio = Studio()
    studio.showMaximized()
    sys.exit(app.exec())
