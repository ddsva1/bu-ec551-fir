#!/usr/bin/env python3
"""Live dashboard for the FIR filter board (Nexys A7) over its USB-UART.

Shows, as the board runs:
  - a scope: the filter's input x, the board's output y, and the expected
    output from the bit-exact Python model, triggered on the input;
  - a spectrum: input and output, plus the input shaped by the designed
    response of the coefficient set in use (coeffs/response.csv);
  - status: input source, cutoff, bypass, link rate, lost packets, and the
    count of outputs checked against the model and how many differed.
It can play the output (or input) on the laptop's speakers or headphones and
record input / output / expected WAV files. With SW3 up (laptop source) it sends
audio to the board: a tone, a sweep, noise, a WAV file or the laptop's mic.

    python host/dashboard.py --list-ports
    python host/dashboard.py --port COM5
    python host/dashboard.py --simulate          (no board: a model of it)
    python host/dashboard.py --replay capture.bin
    python host/dashboard.py --selftest          (offscreen check; exit 1 on failure)

Needs: pip install -r host/requirements.txt
"""
import argparse
import os
import sys
import tempfile
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import fir_link as fl  # noqa: E402

FS = fl.FS
SCOPE_MS = 20
SCOPE_N = FS * SCOPE_MS // 1000
NFFT = 4096
HISTORY = FS * 2

# Colours (dark surface; categorical slots 1-3 and the status pair of the
# project's chart palette, checked for colour-vision deficiency as a set)
SURFACE, PAGE = "#191919", "#0b0b0b"
INK, INK2 = "#efefef", "#9c9c9c"
GRID, AXIS = "#303030", "#474747"
C_IN, C_OUT, C_EXP = "#338ced", "#e76624", "#00a888"
GOOD, CRITICAL = "#0aac23", "#dc3c3d"


# --------------------------------------------------------------------------- data

class Ring:
    """Last `n` samples of several int64 streams (circular), written by the reader thread."""

    def __init__(self, n, names):
        self.n, self.names = n, names
        self.buf = {k: np.zeros(n, dtype=np.int64) for k in names}
        self.total = 0                       # samples ever written; write index = total % n
        self.lock = threading.Lock()

    def push(self, **cols):
        k = len(next(iter(cols.values())))
        if k == 0:
            return
        with self.lock:
            for name, v in cols.items():
                v = np.asarray(v, dtype=np.int64)[-self.n:]
                idx = (self.total + k - len(v) + np.arange(len(v))) % self.n
                self.buf[name][idx] = v
            self.total += k

    def last(self, k):
        """The newest k samples of each stream, oldest first (zeros before the start)."""
        with self.lock:
            idx = (self.total - k + np.arange(k)) % self.n
            return {name: b[idx] for name, b in self.buf.items()}, self.total


class Player:
    """Plays a stream of 48 kHz samples on the laptop's default output device.
    Samples arrive in bursts: a plot redraw holds Python's GIL for up to a few hundred
    ms on a high-DPI screen, and the reader thread and this callback both wait for it.
    So both buffers are generous: playback starts with START of audio queued, the sound
    card keeps LATENCY of its own, and a burst may queue up to CAP. That puts the sound
    about 0.5 s behind the board. (With 40 ms / low latency it cut out several times a
    minute.)

    On average slightly fewer samples arrive than the sound card plays: the USB serial
    driver loses about 0.05-0.3% of them, and the two clocks differ a little. Left alone,
    the queue drains and runs dry about once a minute. So each block is resampled by up
    to MAX_TRIM (normally ~0.3%, inaudible) to hold the queue's smoothed level at START."""

    START, CAP, LATENCY, BLOCK = FS * 250 // 1000, FS * 600 // 1000, 0.25, 1024
    GAIN, MAX_TRIM, SMOOTH = 0.03, 0.01, 0.01        # SMOOTH: per block, ~2 s time constant

    def __init__(self):
        import sounddevice as sd
        self.q = deque()
        self.count = 0
        self.level = None                            # smoothed queue level, samples
        self.lock = threading.Lock()
        self.started = False
        self.stream = sd.OutputStream(samplerate=FS, channels=1, dtype="int16", blocksize=self.BLOCK,
                                      latency=self.LATENCY, callback=self._cb)
        self.stream.start()

    def push(self, samples):
        with self.lock:
            self.q.append(np.asarray(samples, dtype=np.int16))
            self.count += len(samples)
            while self.count > self.CAP and self.q:         # too far behind: drop the oldest
                self.count -= len(self.q.popleft())
            if not self.started and self.count >= self.START:
                self.started = True

    def _cb(self, out, frames, t, status):
        out[:] = 0
        with self.lock:
            if not self.started:
                return
            # take slightly more or fewer than `frames` samples to steer the queue to START
            self.level = self.count if self.level is None else \
                self.level + self.SMOOTH * (self.count - self.level)
            trim = np.clip(self.GAIN * (self.level - self.START) / self.START, -self.MAX_TRIM, self.MAX_TRIM)
            need = frames + int(round(frames * trim))
            buf = np.empty(need, dtype=np.int16)
            got = 0
            while got < need and self.q:
                a = self.q[0]
                take = min(need - got, len(a))
                buf[got:got + take] = a[:take]
                got += take
                if take == len(a):
                    self.q.popleft()
                else:
                    self.q[0] = a[take:]
            self.count -= got
            if got < need:                                   # ran dry: refill before playing again
                out[:got, 0] = buf[:got][:frames]
                self.started = False
                self.level = None
                return
            if need == frames:
                out[:, 0] = buf
            else:                                            # linear-interpolation resample
                pos = np.linspace(0, need - 1, frames)
                out[:, 0] = np.round(np.interp(pos, np.arange(need), buf)).astype(np.int16)

    def close(self):
        self.stream.stop()
        self.stream.close()


class MicSource:
    """The laptop's default microphone as a source of samples for the board."""

    def __init__(self):
        import sounddevice as sd
        self.q = deque()
        self.count = 0
        self.lock = threading.Lock()
        self.stream = sd.InputStream(samplerate=FS, channels=1, dtype="int16", blocksize=480,
                                     callback=self._cb)
        self.stream.start()

    def _cb(self, indata, frames, t, status):
        with self.lock:
            self.q.append(indata[:, 0].astype(np.int64))
            self.count += frames
            while self.count > FS // 5:
                self.count -= len(self.q.popleft())

    def read(self, n):
        out = []
        with self.lock:
            while n > 0 and self.q:
                a = self.q[0]
                take = min(n, len(a))
                out.append(a[:take])
                n -= take
                self.count -= take
                if take == len(a):
                    self.q.popleft()
                else:
                    self.q[0] = a[take:]
        return np.concatenate(out) if out else np.zeros(0, dtype=np.int64)

    def close(self):
        self.stream.stop()
        self.stream.close()


class Recorder:
    def __init__(self):
        self.parts = None
        self.lock = threading.Lock()

    @property
    def active(self):
        return self.parts is not None

    def start(self):
        with self.lock:
            self.parts = {"input": [], "output": [], "expected": []}

    def add(self, x, y, e):
        with self.lock:
            if self.parts is not None:
                self.parts["input"].append(x)
                self.parts["output"].append(y)
                self.parts["expected"].append(e)

    def stop(self, folder):
        with self.lock:
            parts, self.parts = self.parts, None
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        n = 0
        for name, chunks in (parts or {}).items():
            data = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.int64)
            fl.write_wav(folder / f"{name}.wav", data)
            n = len(data)
        return folder, n


def designed_response():
    """{set: (freqs Hz, dB)} from coeffs/response.csv."""
    path = fl.REPO / "coeffs" / "response.csv"
    try:
        d = np.genfromtxt(path, delimiter=",", names=True)
    except OSError:
        return {}
    names = d.dtype.names
    return {i: (d[names[0]], d[name]) for i, name in enumerate(names[1:])}


def dbfs_spectrum(v):
    w = np.hanning(len(v))
    X = np.abs(np.fft.rfft(v * w)) * 2 / w.sum() / 32768
    return 20 * np.log10(X + 1e-9)


def trigger(x, n):
    """Start index of an n-sample window of x beginning at a rising zero crossing
    (the latest one that leaves a full window), or the last window if none."""
    if len(x) < 2 * n:
        return max(0, len(x) - n)
    lo = len(x) - 2 * n
    seg = x[lo:len(x) - n + 1]
    hyst = max(64, int(np.std(x[-2 * n:]) * 0.05))
    idx = np.nonzero((seg[:-1] < -hyst) & (seg[1:] >= 0))[0]
    if len(idx) == 0:
        idx = np.nonzero((seg[:-1] < 0) & (seg[1:] >= 0))[0]
    return lo + int(idx[-1]) + 1 if len(idx) else len(x) - n


# --------------------------------------------------------------------------- window

def build_app(args):
    from PyQt6 import QtCore, QtGui, QtWidgets
    import pyqtgraph as pg

    pg.setConfigOptions(antialias=True, background=SURFACE, foreground=INK2)
    params = fl.load_params()
    cutoffs = params["cutoffs"]
    response = designed_response()

    class Dashboard(QtWidgets.QMainWindow):
        def __init__(self, port, board=None, title=""):
            super().__init__()
            self.setWindowTitle("FIR filter board - live" + (f" ({title})" if title else ""))
            self.resize(1280, 800)
            self.board = board                         # SimulatedBoard, for its switches
            self.ring = Ring(HISTORY, ["x", "y", "e", "ok"])
            self.recorder = Recorder()
            self.player = None
            self.play_what = None
            self.mic = None
            self.state = {"set": None, "bypass": False, "laptop": False}
            self.freeze = False
            self.t_refresh = 0.0
            self.rate = 0.0
            self._last = (time.monotonic(), 0)
            self.source = fl.ToneSource((1000.0, 5000.0), (0.3, 0.1))
            self.link = fl.Link(port, source=self.source, on_block=self._on_block,
                                capture=args.capture)
            self._build_ui()
            self.link.start()
            self.timer = QtCore.QTimer(self)
            self.timer.timeout.connect(self.refresh)
            self.timer.start(50)                      # 20 frames/s

        # ---- reader thread
        def _on_block(self, blk, exp, ok):
            self.ring.push(x=blk.x, y=blk.y, e=exp, ok=ok.astype(np.int64))
            self.state = {"set": int(blk.set[-1]), "bypass": bool(blk.bypass[-1]),
                          "laptop": bool(blk.laptop[-1])}
            if self.recorder.active:
                self.recorder.add(blk.x, blk.y, exp)
            p, what = self.player, self.play_what
            if p is not None and what is not None:
                p.push({"output": blk.y, "input": blk.x, "expected": exp}[what])

        # ---- layout
        def _build_ui(self):
            root = QtWidgets.QWidget()
            root.setStyleSheet(f"background:{PAGE}; color:{INK}; font-family:'Segoe UI',system-ui,sans-serif;")
            self.setCentralWidget(root)
            lay = QtWidgets.QHBoxLayout(root)
            lay.setContentsMargins(12, 12, 12, 12)
            lay.setSpacing(12)

            plots = pg.GraphicsLayoutWidget()
            plots.setStyleSheet(f"background:{SURFACE}; border-radius:6px;")
            lay.addWidget(plots, 1)
            label_style = {"color": INK2, "font-size": "10pt"}

            self.scope = plots.addPlot(row=0, col=0)
            self.scope.setTitle(f"Scope: last {SCOPE_MS} ms, triggered on the input", color=INK, size="11pt")
            self.scope.setLabel("bottom", "time", units="ms", **label_style)
            self.scope.setLabel("left", "fraction of full scale", **label_style)
            self.scope.setYRange(-1.05, 1.05)
            self.scope.setXRange(0, SCOPE_MS, padding=0)
            self.scope.showGrid(x=True, y=True, alpha=0.25)
            self.scope.addLegend(offset=(10, 8), labelTextColor=INK2, brush=pg.mkBrush(SURFACE + "cc"))
            t = np.arange(SCOPE_N) * 1000 / FS
            self.t = t
            # Data lines are 1 px: Qt draws antialiased lines wider than 1 px about 30x
            # slower (about 0.5 s per frame here), which holds up the reader thread too.
            self.c_in = self.scope.plot(t, np.zeros(SCOPE_N), pen=pg.mkPen(C_IN, width=1), name="input x")
            self.c_out = self.scope.plot(t, np.zeros(SCOPE_N), pen=pg.mkPen(C_OUT, width=1), name="output y (board)")
            self.c_exp = self.scope.plot(t, np.zeros(SCOPE_N), connect="finite",
                                         pen=pg.mkPen(C_EXP, width=1, style=QtCore.Qt.PenStyle.DashLine),
                                         name="expected (Python model)")

            self.spec = plots.addPlot(row=1, col=0)
            self.spec.setTitle(f"Spectrum: last {NFFT} samples ({NFFT * 1000 // FS} ms), Hann window",
                               color=INK, size="11pt")
            self.spec.setLabel("bottom", "frequency", units="Hz", **label_style)
            self.spec.setLabel("left", "level", units="dBFS", **label_style)
            self.spec.setYRange(-120, 0)
            self.spec.setXRange(0, FS / 2, padding=0)
            self.spec.showGrid(x=True, y=True, alpha=0.25)
            self.spec.addLegend(offset=(-10, 8), labelTextColor=INK2, brush=pg.mkBrush(SURFACE + "cc"))
            self.f = np.fft.rfftfreq(NFFT, 1 / FS)
            z = np.full(len(self.f), -200.0)
            self.s_in = self.spec.plot(self.f, z, pen=pg.mkPen(C_IN, width=1), name="input")
            self.s_out = self.spec.plot(self.f, z, pen=pg.mkPen(C_OUT, width=1), name="output")
            self.s_exp = self.spec.plot(self.f, z, pen=pg.mkPen(C_EXP, width=1),
                                        name="input x designed response")
            for c in (self.s_in, self.s_out, self.s_exp):         # more points than pixels
                c.setDownsampling(auto=True, method="peak")
                c.setClipToView(True)
                c.setSkipFiniteCheck(True)
            for p in (self.scope, self.spec):
                for ax in ("left", "bottom"):
                    p.getAxis(ax).setPen(pg.mkPen(AXIS))
                    p.getAxis(ax).setTextPen(pg.mkPen(INK2))

            # hover readouts
            self.readout = {}
            for name, plot in (("scope", self.scope), ("spec", self.spec)):
                vline = pg.InfiniteLine(angle=90, movable=False, pen=pg.mkPen(INK2, width=1))
                vline.setVisible(False)
                txt = pg.TextItem(color=INK, fill=pg.mkBrush(PAGE + "dd"), anchor=(0, 1))
                txt.setVisible(False)
                plot.addItem(vline, ignoreBounds=True)
                plot.addItem(txt, ignoreBounds=True)
                self.readout[name] = (plot, vline, txt)
            plots.scene().sigMouseMoved.connect(self._hover)

            # ---- side panel
            side = QtWidgets.QWidget()
            side.setFixedWidth(330)
            side.setStyleSheet(f"QGroupBox {{ border:1px solid {GRID}; border-radius:6px; margin-top:14px;"
                               f" padding:8px; color:{INK2}; }}"
                               f"QGroupBox::title {{ subcontrol-origin: margin; left:8px; padding:0 4px; }}"
                               f"QLabel {{ color:{INK}; }}"
                               f"QComboBox, QPushButton {{ background:{SURFACE}; color:{INK};"
                               f" border:1px solid {AXIS}; border-radius:4px; padding:4px 8px; }}"
                               f"QPushButton:checked {{ background:{CRITICAL}; color:white; }}"
                               f"QCheckBox {{ color:{INK}; }}"
                               f"QCheckBox::indicator {{ width:14px; height:14px; border:1px solid {INK2};"
                               f" border-radius:3px; background:{SURFACE}; }}"
                               f"QCheckBox::indicator:checked {{ background:{C_IN}; border-color:{C_IN}; }}")
            sl = QtWidgets.QVBoxLayout(side)
            sl.setContentsMargins(0, 0, 0, 0)
            lay.addWidget(side)

            def group(title):
                g = QtWidgets.QGroupBox(title)
                form = QtWidgets.QFormLayout(g)
                form.setLabelAlignment(QtCore.Qt.AlignmentFlag.AlignLeft)
                sl.addWidget(g)
                return form

            def value(form, label):
                v = QtWidgets.QLabel("-")
                v.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
                lab = QtWidgets.QLabel(label)
                lab.setStyleSheet(f"color:{INK2};")
                form.addRow(lab, v)
                return v

            f = group("Board")
            self.v_source = value(f, "Input")
            self.v_cutoff = value(f, "Filter")
            self.v_link = value(f, "Link")
            self.v_lost = value(f, "Lost / re-locks")
            self.v_err = value(f, "Board error flags")

            f = group("Bit-exact check")
            self.v_verdict = QtWidgets.QLabel("-")
            self.v_verdict.setStyleSheet("font-size:13pt; font-weight:600;")
            f.addRow(self.v_verdict)
            self.v_checked = value(f, "Outputs checked")
            self.v_mism = value(f, "Differ from model")
            self.v_last = value(f, "Last difference")

            f = group("Laptop audio to the board (SW3 up)")
            self.cb_source = QtWidgets.QComboBox()
            self.cb_source.addItems(["Tone 1 kHz + 5 kHz", "Sweep 50 Hz - 20 kHz", "Noise",
                                     "WAV file...", "Laptop microphone"])
            self.src_index = 0                       # the entry actually in use
            self.cb_source.activated.connect(self._pick_source)   # fires even when re-picking the same entry
            f.addRow(self.cb_source)
            self.v_ahead = value(f, "Buffered ahead")
            self.v_srcinfo = value(f, "Source")
            self.v_srcinfo.setText("tone")

            f = group("Laptop output")
            self.cb_play = QtWidgets.QComboBox()
            self.cb_play.addItems(["Play: off", "Play: output", "Play: input", "Play: expected"])
            self.cb_play.currentIndexChanged.connect(self._pick_play)
            f.addRow(self.cb_play)
            self.bt_rec = QtWidgets.QPushButton("Record WAV")
            self.bt_rec.setCheckable(True)
            self.bt_rec.toggled.connect(self._record)
            f.addRow(self.bt_rec)
            self.cb_freeze = QtWidgets.QCheckBox("Freeze plots")
            self.cb_freeze.toggled.connect(lambda on: setattr(self, "freeze", on))
            f.addRow(self.cb_freeze)

            if self.board is not None:
                f = group("Simulated board switches")
                self.ck_laptop = QtWidgets.QCheckBox("SW3  source: laptop")
                self.ck_bypass = QtWidgets.QCheckBox("SW0  bypass")
                self.cb_set = QtWidgets.QComboBox()
                self.cb_set.addItems([f"SW2:1 = {i}: {c} Hz" for i, c in enumerate(cutoffs)])
                self.cb_set.setCurrentIndex(self.board.set_sel)
                self.ck_laptop.setChecked(self.board.laptop)
                self.ck_bypass.setChecked(self.board.bypass)
                self.ck_laptop.toggled.connect(lambda on: self.board.set_switches(laptop=on))
                self.ck_bypass.toggled.connect(lambda on: self.board.set_switches(bypass=on))
                self.cb_set.currentIndexChanged.connect(lambda i: self.board.set_switches(set_sel=i))
                f.addRow(self.ck_laptop)
                f.addRow(self.ck_bypass)
                f.addRow(self.cb_set)
            sl.addStretch(1)
            self.status = QtWidgets.QLabel("")
            self.status.setWordWrap(True)
            self.status.setMinimumHeight(64)
            self.status.setStyleSheet(f"color:{INK2};")
            sl.addWidget(self.status)

        # ---- controls
        def _pick_source(self, i):
            def keep_old():                          # show the source that is really still playing
                self.cb_source.setCurrentIndex(self.src_index)

            src, info, mic = None, "", None
            try:
                if i == 0:
                    src, info = fl.ToneSource((1000.0, 5000.0), (0.3, 0.1)), "tone"
                elif i == 1:
                    src, info = fl.SweepSource(), "sweep, 10 s, repeating"
                elif i == 2:
                    src, info = fl.NoiseSource(), "white noise"
                elif i == 3:
                    path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Audio file", "", "WAV files (*.wav)")
                    if not path:
                        keep_old()
                        return
                    src = fl.WavSource(path, loop=True)
                    info = f"{Path(path).name} ({len(src.samples) / FS:.0f} s, looping)"
                else:
                    mic = MicSource()
                    src, info = mic, "laptop mic (use headphones: speakers feed back)"
            except Exception as e:                                   # no audio device, bad file
                keep_old()
                self.status.setText(f"Source not changed: {e}")
                QtWidgets.QMessageBox.warning(self, "Source not changed", str(e))
                return
            if self.mic is not None:                                 # only now drop the old mic
                self.mic.close()
            self.mic = mic
            self.link.source = src
            self.src_index = i
            self.v_srcinfo.setText(info)
            self.status.setText(f"Laptop audio: {info}. The board plays it when SW3 is up.")

        def _pick_play(self, i):
            what = [None, "output", "input", "expected"][i]
            if what and self.player is None:
                try:
                    self.player = Player()
                except Exception as e:
                    self.status.setText(f"No audio output: {e}")
                    self.cb_play.setCurrentIndex(0)
                    return
            self.play_what = what

        def _record(self, on, folder=None):
            if on:
                self.recorder.start()
                self.status.setText("Recording...")
            else:
                folder = folder or (Path.cwd() / "recordings" / datetime.now().strftime("%Y%m%d-%H%M%S"))
                out, n = self.recorder.stop(folder)
                breakable = str(out).replace(os.sep, os.sep + "​")    # let the label wrap the path
                self.status.setText(f"Saved {n / FS:.1f} s as input.wav, output.wav and expected.wav in {breakable}")
                self.status.setToolTip(str(out))

        def _hover(self, pos):
            for name, (plot, vline, txt) in self.readout.items():
                inside = plot.sceneBoundingRect().contains(pos)
                vline.setVisible(inside)
                txt.setVisible(inside)
                if not inside:
                    continue
                p = plot.vb.mapSceneToView(pos)
                vline.setPos(p.x())
                if name == "scope":
                    i = int(np.clip(round(p.x() * FS / 1000), 0, SCOPE_N - 1))
                    vals = [c.getData()[1] for c in (self.c_in, self.c_out, self.c_exp)]
                    txt.setText(f"{self.t[i]:.2f} ms\nx {vals[0][i]:+.4f}\ny {vals[1][i]:+.4f}\n"
                                f"expected {vals[2][i]:+.4f}")
                else:
                    i = int(np.clip(np.searchsorted(self.f, p.x()), 0, len(self.f) - 1))
                    vals = [c.getData()[1] for c in (self.s_in, self.s_out, self.s_exp)]
                    txt.setText(f"{self.f[i]:.0f} Hz\ninput {vals[0][i]:.1f} dB\noutput {vals[1][i]:.1f} dB\n"
                                f"expected {vals[2][i]:.1f} dB")
                txt.setPos(p.x(), p.y())

        # ---- redraw
        def refresh(self):
            t_start = time.perf_counter()
            try:
                self._refresh()
            finally:
                dt = time.perf_counter() - t_start
                self.t_refresh = 0.9 * self.t_refresh + 0.1 * dt

        def _refresh(self):
            L = self.link
            if L.error is not None:
                self.status.setText(f"Link stopped: {L.error}")
            now = time.monotonic()
            t0, n0 = self._last
            if now - t0 >= 0.5:
                self.rate = (L.parser.packets - n0) / (now - t0)
                self._last = (now, L.parser.packets)
            st = self.state
            if st["set"] is None:
                self.v_source.setText("waiting for the board...")
            else:
                self.v_source.setText("laptop (SW3 up)" if st["laptop"] else "on-board microphone")
                self.v_cutoff.setText("bypass (y = x)" if st["bypass"]
                                      else f"low-pass {cutoffs[st['set']]} Hz (set {st['set']})")
            self.v_link.setText(f"{self.rate / 1000:.1f} k packets/s" + ("" if L.parser.locked else ", not locked"))
            self.v_lost.setText(f"{L.parser.lost} / {L.parser.resyncs}")
            self.v_err.setText(str(L.board_errors))
            c = L.checker
            self.v_checked.setText(f"{c.checked:,}")
            self.v_mism.setText(f"{c.mismatches:,}")
            if c.checked == 0:
                self.v_verdict.setText("- waiting")
                self.v_verdict.setStyleSheet(f"font-size:13pt; font-weight:600; color:{INK2};")
            elif c.mismatches == 0:
                self.v_verdict.setText("●  bit-exact")
                self.v_verdict.setStyleSheet(f"font-size:13pt; font-weight:600; color:{GOOD};")
            else:
                self.v_verdict.setText("●  outputs differ")
                self.v_verdict.setStyleSheet(f"font-size:13pt; font-weight:600; color:{CRITICAL};")
            if c.last_mismatch:
                tm, x, y, e = c.last_mismatch
                self.v_last.setText(f"{time.time() - tm:.0f} s ago: y {y}, expected {e}")
            pc = L.pacer
            self.v_ahead.setText(f"{pc.sent - pc.taken} samples ({(pc.sent - pc.taken) * 1000 / FS:.0f} ms)"
                                 if pc.active else "not in laptop mode")
            if getattr(L, "source_ended", False) and isinstance(L.source, fl.WavSource) and L.source.done:
                self.v_srcinfo.setText("file finished")

            if self.freeze:
                return
            d, total = self.ring.last(max(2 * SCOPE_N, NFFT))
            if total == 0:
                return
            i = trigger(d["x"][-2 * SCOPE_N:], SCOPE_N) + len(d["x"]) - 2 * SCOPE_N
            sl = slice(i, i + SCOPE_N)
            e = d["e"][sl] / 32768
            e = np.where(d["ok"][sl] > 0, e, np.nan)
            self.c_in.setData(self.t, d["x"][sl] / 32768)
            self.c_out.setData(self.t, d["y"][sl] / 32768)
            self.c_exp.setData(self.t, e)
            xs, ys = d["x"][-NFFT:].astype(float), d["y"][-NFFT:].astype(float)
            sx, sy = dbfs_spectrum(xs), dbfs_spectrum(ys)
            self.s_in.setData(self.f, sx)
            self.s_out.setData(self.f, sy)
            if st["set"] is not None:
                if st["bypass"] or st["set"] not in response:
                    h = np.zeros(len(self.f))
                else:
                    fr, db = response[st["set"]]
                    h = np.interp(self.f, fr, db)
                self.s_exp.setData(self.f, np.maximum(sx + h, -200))

        def closeEvent(self, ev):
            self.timer.stop()
            self.link.close()
            for a in (self.player, self.mic):
                if a is not None:
                    a.close()
            super().closeEvent(ev)

    return QtWidgets, Dashboard


# --------------------------------------------------------------------------- main

def list_ports():
    from serial.tools import list_ports as lp
    ports = list(lp.comports())
    if not ports:
        print("no serial ports found (is the board plugged in and switched on?)")
    for p in ports:
        tag = "  <- FTDI (Digilent board)" if p.vid == 0x0403 else ""
        print(f"{p.device:8s} {p.description}{tag}")
    print("The Nexys A7 shows up as an FTDI USB serial port. If there are two, the UART is "
          "usually the higher-numbered one.")


def selftest(QtWidgets, Dashboard, args):
    """Offscreen: model board, microphone then laptop mode, recording; checks the numbers."""
    app = QtWidgets.QApplication.instance()
    board = fl.SimulatedBoard(laptop=False, set_sel=2)
    win = Dashboard(board, board=board, title="selftest")
    win.show()
    rec_dir = Path(tempfile.mkdtemp(prefix="fir_dash_"))
    fails = []

    def run_for(secs):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)

    run_for(1.0)
    win.bt_rec.setChecked(True)
    win.ck_laptop.setChecked(True)
    run_for(2.0)
    win.cb_set.setCurrentIndex(0)
    win.ck_bypass.setChecked(True)
    run_for(0.7)
    win.ck_bypass.setChecked(False)
    run_for(1.0)
    win.bt_rec.blockSignals(True)
    win.bt_rec.setChecked(False)
    win.bt_rec.blockSignals(False)
    win._record(False, folder=rec_dir)
    win.refresh()
    if args.screenshot:
        win.grab().save(str(args.screenshot))
        print(f"screenshot: {args.screenshot}")

    L = win.link
    c = L.checker
    print(f"packets {L.parser.packets}, checked {c.checked}, mismatches {c.mismatches}, lost {L.parser.lost}, "
          f"laptop ahead {L.pacer.sent - L.pacer.taken}; redraw {win.t_refresh * 1000:.1f} ms; "
          f"model board skipped {-board.skipped / FS:.2f} s (GUI stalls); recordings in {rec_dir}")
    if L.error is not None:
        fails.append(f"link error: {L.error}")
    if L.parser.packets < FS * 3:
        fails.append(f"only {L.parser.packets} packets in 4.7 s")
    if c.checked < FS * 2 or c.mismatches:
        fails.append(f"checked {c.checked}, mismatches {c.mismatches}")
    if not L.pacer.active or L.pacer.taken < FS:
        fails.append("laptop mode did not take the laptop's samples")
    if win.state != {"set": 0, "bypass": False, "laptop": True}:
        fails.append(f"status shows {win.state}")
    y = win.c_out.getData()[1]
    if y is None or not np.all(np.isfinite(y)) or np.max(np.abs(y)) < 0.01:
        fails.append("scope shows no output")
    if np.max(win.s_out.getData()[1]) < -40:
        fails.append("spectrum shows no output")
    for name in ("input", "output", "expected"):
        p = rec_dir / f"{name}.wav"
        if not p.exists() or p.stat().st_size < FS * 2 * 2:          # at least 2 s
            fails.append(f"{name}.wav missing or short")
    if not fails:
        x = fl.read_wav_48k_mono(rec_dir / "input.wav")
        tone = fl.ToneSource((1000.0, 5000.0), (0.3, 0.1)).read(FS * 10)
        # the laptop starts its tone from the beginning when the board switches to it
        starts = [i for i in np.nonzero(x == tone[0])[0] if np.array_equal(x[i:i + 4800], tone[:4800])]
        if not starts:
            fails.append("recorded input does not contain the tone the laptop sent")
    win.close()
    for f in fails:
        print("FAIL: " + f)
    print("PASS" if not fails else "FAIL")
    return 0 if not fails else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--port", help="the board's serial port (COM5, /dev/ttyUSB1, ...)")
    g.add_argument("--simulate", action="store_true", help="no board: run a model of it")
    g.add_argument("--replay", type=Path, help="play back a capture of the board's bytes")
    g.add_argument("--list-ports", action="store_true")
    g.add_argument("--selftest", action="store_true", help="offscreen test with the model board")
    ap.add_argument("--capture", type=Path, help="also save the board's bytes to this file")
    ap.add_argument("--screenshot", type=Path, help="selftest: save a picture of the window")
    args = ap.parse_args(argv)

    if args.list_ports:
        list_ports()
        return 0
    if not (args.port or args.simulate or args.replay or args.selftest):
        list_ports()
        print("\nchoose one: --port COMx, --simulate or --replay FILE")
        return 2
    if args.selftest:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
        if fonts.is_dir():                         # the offscreen platform has no fonts of its own
            os.environ.setdefault("QT_QPA_FONTDIR", str(fonts))
    QtWidgets, Dashboard = build_app(args)
    app = QtWidgets.QApplication(sys.argv[:1])
    if args.selftest:
        return selftest(QtWidgets, Dashboard, args)
    if args.simulate:
        board = fl.SimulatedBoard(laptop=False, set_sel=2)
        win = Dashboard(board, board=board, title="simulated board")
    elif args.replay:
        win = Dashboard(fl.ReplaySerial(args.replay, loop=True), title=f"replay of {args.replay.name}")
    else:
        try:
            port = fl.Link.open_serial(args.port)
        except Exception as e:
            print(f"cannot open {args.port}: {e}")
            return 1
        win = Dashboard(port, title=args.port)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
