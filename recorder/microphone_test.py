#!/usr/bin/env python3

"""Full-screen live frequency histograms for up to three UltraMic inputs."""

import os
import re
import signal
import subprocess
import threading
import tkinter as tk

import numpy as np


SAMPLE_RATE = 384000
DISPLAY_MIC_COUNT = 3
FFT_SAMPLES = 16384
BAR_COUNT = 48
APPDIR = os.path.dirname(os.path.abspath(__file__))
MIC_SEARCH_TERMS = ("ultramic384k", "ultramic", "dodotronic")


def discover_microphones():
    try:
        result = subprocess.run(
            ["arecord", "-l"], capture_output=True, text=True, check=False
        )
    except Exception:
        return []

    devices = []
    for line in result.stdout.splitlines():
        if not any(term in line.lower() for term in MIC_SEARCH_TERMS):
            continue
        match = re.search(
            r"card\s+(\d+):\s*([^\s\[]+).*device\s+(\d+):",
            line,
            re.IGNORECASE,
        )
        if not match:
            continue
        card_number, card_id, device_number = match.groups()
        devices.append({
            "card_number": int(card_number),
            "card_id": card_id,
            "device_number": int(device_number),
            "alsa_device": f"plughw:CARD={card_id},DEV={device_number}",
        })
    devices.sort(key=lambda item: (item["card_number"], item["device_number"]))
    return devices


class MicReader:
    def __init__(self, device):
        self.device = device
        self.process = None
        self.spectrum = np.zeros(BAR_COUNT, dtype=float)
        self.peak = 0.0
        self.error = ""
        self.running = True
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        command = [
            "arecord", "-D", self.device["alsa_device"], "-t", "raw",
            "-f", "S16_LE", "-r", str(SAMPLE_RATE), "-c", "1", "-q",
        ]
        try:
            self.process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                preexec_fn=os.setsid,
            )
            window = np.hanning(FFT_SAMPLES)
            while self.running:
                raw = self.process.stdout.read(FFT_SAMPLES * 2)
                if len(raw) < FFT_SAMPLES * 2:
                    if self.running:
                        self.error = "Input stopped"
                    break
                samples = np.frombuffer(raw, dtype="<i2").astype(np.float32)
                peak = float(np.max(np.abs(samples))) / 32768.0
                fft = np.abs(np.fft.rfft(samples * window))
                db = 20.0 * np.log10(fft + 1.0)
                edges = np.linspace(0, len(db), BAR_COUNT + 1, dtype=int)
                bars = np.array([
                    float(np.max(db[edges[i]:max(edges[i] + 1, edges[i + 1])]))
                    for i in range(BAR_COUNT)
                ])
                bars = np.clip((bars - 35.0) / 65.0, 0.0, 1.0)
                with self.lock:
                    self.spectrum = bars
                    self.peak = peak
        except Exception as exc:
            self.error = str(exc)
        finally:
            self._stop_process()

    def snapshot(self):
        with self.lock:
            return self.spectrum.copy(), self.peak, self.error

    def _stop_process(self):
        proc = self.process
        if proc is None or proc.poll() is not None:
            return
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGINT)
            proc.wait(timeout=2)
        except Exception:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                pass

    def stop(self):
        self.running = False
        self._stop_process()


class MicrophoneTestApp:
    def __init__(self, root):
        self.root = root
        self.closing = False
        self.devices = discover_microphones()
        self.readers = [MicReader(device) for device in self.devices[:DISPLAY_MIC_COUNT]]
        self.canvases = []
        self.status_labels = []

        root.title("Parturition Pal Microphone Test")
        root.configure(bg="black")
        root.overrideredirect(True)
        root.attributes("-fullscreen", True)
        root.attributes("-topmost", True)

        header = tk.Frame(root, bg="black")
        header.pack(fill="x", padx=12, pady=(6, 2))
        tk.Label(
            header, text="LIVE MICROPHONE TEST", bg="black", fg="white",
            font=("Arial", 18, "bold"),
        ).pack(side="left")
        tk.Label(
            header, text="0–192 kHz", bg="black", fg="#bbbbbb",
            font=("Arial", 12, "bold"),
        ).pack(side="left", padx=18)
        tk.Button(
            header, text="BACK", command=self.close, bg="#eeeeee", fg="black",
            font=("Arial", 14, "bold"), width=8,
        ).pack(side="right")

        body = tk.Frame(root, bg="black")
        body.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        for index in range(DISPLAY_MIC_COUNT):
            row = tk.Frame(body, bg="#161616", bd=2, relief="groove")
            row.pack(fill="both", expand=True, pady=3)
            left = tk.Frame(row, bg="#161616", width=155)
            left.pack(side="left", fill="y")
            left.pack_propagate(False)
            tk.Label(
                left, text=f"MIC {index + 1}", bg="#161616", fg="white",
                font=("Arial", 17, "bold"),
            ).pack(pady=(18, 2))
            status = tk.Label(
                left, text="CONNECTING" if index < len(self.readers) else "NOT CONNECTED",
                bg="#161616", fg="#ffcc00" if index < len(self.readers) else "#ff5252",
                font=("Arial", 10, "bold"), wraplength=145,
            )
            status.pack()
            canvas = tk.Canvas(row, bg="#050505", highlightthickness=0)
            canvas.pack(side="left", fill="both", expand=True, padx=(0, 5), pady=5)
            self.canvases.append(canvas)
            self.status_labels.append(status)

        root.bind("<Escape>", lambda event: self.close())
        self.update_graphs()

    def draw_graph(self, canvas, values, connected):
        canvas.delete("all")
        width = max(10, canvas.winfo_width())
        height = max(10, canvas.winfo_height())
        for fraction in (0.25, 0.5, 0.75):
            y = int(height * fraction)
            canvas.create_line(0, y, width, y, fill="#222222")
        if not connected:
            canvas.create_text(
                width // 2, height // 2, text="NO SIGNAL",
                fill="#555555", font=("Arial", 18, "bold"),
            )
            return
        gap = 2
        bar_width = width / BAR_COUNT
        for i, value in enumerate(values):
            x0 = int(i * bar_width) + gap
            x1 = int((i + 1) * bar_width) - gap
            y0 = int(height - value * (height - 8))
            frequency_khz = (i + 0.5) * (SAMPLE_RATE / 2 / BAR_COUNT) / 1000
            color = "#00e676" if frequency_khz >= 20 else "#29b6f6"
            canvas.create_rectangle(x0, y0, x1, height, fill=color, outline="")

    def update_graphs(self):
        if self.closing:
            return
        for index in range(DISPLAY_MIC_COUNT):
            if index >= len(self.readers):
                self.draw_graph(self.canvases[index], np.zeros(BAR_COUNT), False)
                continue
            values, peak, error = self.readers[index].snapshot()
            connected = not error
            self.draw_graph(self.canvases[index], values, connected)
            if error:
                self.status_labels[index].config(text=error, fg="#ff5252")
            else:
                percent = min(100, int(peak * 100))
                self.status_labels[index].config(text=f"LIVE  •  PEAK {percent}%", fg="#00e676")
        self.root.after(120, self.update_graphs)

    def close(self):
        if self.closing:
            return
        self.closing = True
        for reader in self.readers:
            reader.stop()
        try:
            self.root.attributes("-topmost", False)
            self.root.withdraw()
            self.root.update_idletasks()
        except Exception:
            pass
        kiosk_start = f"{APPDIR}/start_kiosk.sh"
        try:
            os.execl(kiosk_start, kiosk_start)
        except Exception:
            self.closing = False
            self.root.deiconify()
            self.root.attributes("-topmost", True)


if __name__ == "__main__":
    window = tk.Tk()
    MicrophoneTestApp(window)
    window.mainloop()
