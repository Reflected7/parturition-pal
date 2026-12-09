#!/usr/bin/env python3

import os
import glob
import json
import queue
import re
import select
import shutil
import signal
import subprocess
import threading
import time
import platform
from datetime import datetime
from pathlib import Path
import tkinter as tk
from PIL import Image, ImageDraw, ImageFont, ImageTk

def format_elapsed_hhmmss(total_seconds):
    """Format elapsed seconds as HH:MM:SS, capped visually at 99:59:59."""
    try:
        total_seconds = int(float(total_seconds))
    except Exception:
        total_seconds = 0
    if total_seconds < 0:
        total_seconds = 0
    hours = min(total_seconds // 3600, 99)
    minutes = (total_seconds % 3600) // 60
    seconds = total_seconds % 60
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def format_available_hours(total_seconds):
    """Format drive capacity in hours without switching to day notation."""
    total_minutes = max(0, int(total_seconds)) // 60
    hours = total_minutes // 60
    minutes = total_minutes % 60
    return f"{hours} hours {minutes:02d} min"


def recording_paths(mountpoint, started_at):
    """Keep all recordings for a calendar day under one dated folder."""
    folder = Path(mountpoint) / RECORDINGS_FOLDER_NAME / started_at.strftime("%Y-%m-%d")
    session_id = started_at.strftime("%Y%m%d_%H%M%S_%f")
    return (
        folder,
        session_id,
        folder / f"session_{session_id}.txt",
        camera_segment_path(folder, 1, started_at),
    )


def camera_segment_path(folder, segment_number, started_at):
    return Path(folder) / f"{segment_number:02d}_camera_{started_at.strftime('%Y%m%d_%H%M%S_%f')}.mp4"


def video_overlay_strings(start_monotonic, now_wall, now_monotonic):
    elapsed_minutes = max(0, int(now_monotonic - start_monotonic)) // 60
    return (now_wall.strftime("%Y-%m-%d"), now_wall.strftime("%H:%M:%S"),
            f"{elapsed_minutes // 60:02d}:{elapsed_minutes % 60:02d}")



TARGET_SAMPLE_RATE = 384000
CHANNELS = 1
BYTES_PER_SAMPLE = 2
BYTES_PER_SECOND = TARGET_SAMPLE_RATE * CHANNELS * BYTES_PER_SAMPLE

CHUNK_SECONDS = 300
RECORDINGS_FOLDER_NAME = "USV_recordings"
DISPLAY_MIC_COUNT = 3

GOOD_USB_FILESYSTEMS = {"exfat", "vfat"}
PREFERRED_USB_LABEL = "USV_FLASH"
FORMAT_HELPER = Path("/usr/local/sbin/usv_format_usb")
STATE_DIR = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "parturition-pal"
TOUCHSCREEN_WIDTH = 800
TOUCHSCREEN_HEIGHT = 480
CAMERA_WIDTH = 160
CAMERA_HEIGHT = 120
CAMERA_FRAME_BYTES = CAMERA_WIDTH * CAMERA_HEIGHT * 3
VIDEO_SIZE = 320
VIDEO_FPS = 9
VIDEO_SEGMENT_SECONDS = 1800

MIC_SEARCH_TERMS = [
    "Ultramic384K",
    "Ultramic",
    "DODOTRONIC",
]


class USVStatusApp:
    def __init__(self, root):
        self.root = root
        self.root.title("USV Recording Control")
        self.root.configure(bg="#eeeeee")

        self.recording = False
        self.current_arecord_process = None
        self.current_arecord_processes = {}
        self.recording_thread = None
        self.session_folder = None
        self.session_id = None
        self.session_log_path = None
        self.chunk_index = 0
        self.record_start_time = None
        self.last_recording_seconds = None
        self.session_files = []

        self.usb_info = None
        self.mic_ok = False
        self.alsa_device = None
        self.alsa_devices = []
        # Mouse identifiers are intentionally session-only. A fresh app launch
        # must never inherit names from a previous litter or recording session.
        self.mic_names = ["" for _ in range(DISPLAY_MIC_COUNT)]
        self.mic_name_dialog = None
        self.session_mic_names = []
        self.mic_session_folders = {}
        self.format_confirmation = None
        self.format_confirmation_deadline = 0
        self.format_in_progress = False
        self.eject_in_progress = False
        self.usb_ejected = False

        self.camera_stop_event = threading.Event()
        self.camera_frames = queue.Queue(maxsize=1)
        self.camera_process = None
        self.camera_state = None
        self.camera_last_frame = 0
        self.camera_frame_lock = threading.Lock()
        self.camera_latest_frame = None
        self.camera_latest_frame_time = 0
        self.video_thread = None
        self.video_process = None
        self.video_path = None
        self.video_error = None

        self.power_saving_active = False
        self.saved_wifi_soft_blocked = None
        self.saved_bluetooth_soft_blocked = None

        self.notifications_suppressed = False
        self.killed_notification_processes = []

        self.root.update_idletasks()
        self.screen_w = self.root.winfo_screenwidth()
        self.screen_h = self.root.winfo_screenheight()

        self.force_fullscreen()

        # Re-apply fullscreen after startup because the Pi desktop sometimes reports
        # screen geometry too early on the first launch.
        self.root.after(250, self.force_fullscreen)
        self.root.after(750, self.force_fullscreen)
        self.root.after(1500, self.force_fullscreen)
        self.root.after(3000, self.force_fullscreen)

        self.root.bind("<Escape>", lambda event: self.close_app())

        self.set_font_sizes()
        self.build_ui()
        threading.Thread(target=self.camera_worker, daemon=True).start()
        self.update_camera_view()

        # Policy: Bluetooth should always remain off.
        try:
            self.force_bluetooth_off()
        except Exception:
            pass

        self.refresh_status_loop()
        self.clock_loop()
        self.record_timer_loop()

    def set_font_sizes(self):
        h = self.screen_h

        if h <= 480:
            self.font_clock = ("Arial", 18, "bold")
            self.font_title = ("Arial", 15, "bold")
            self.font_status = ("Arial", 13, "bold")
            self.font_middle = ("Arial", 20, "bold")
            self.font_big = ("Arial", 16, "bold")
            self.font_button = ("Arial", 19, "bold")
            self.font_small_button = ("Arial", 13, "bold")
            self.pad = 4
            self.bottom_ipady = 8
        elif h <= 720:
            self.font_clock = ("Arial", 22, "bold")
            self.font_title = ("Arial", 16, "bold")
            self.font_status = ("Arial", 15, "bold")
            self.font_middle = ("Arial", 26, "bold")
            self.font_big = ("Arial", 19, "bold")
            self.font_button = ("Arial", 23, "bold")
            self.font_small_button = ("Arial", 15, "bold")
            self.pad = 5
            self.bottom_ipady = 10
        else:
            self.font_clock = ("Arial", 26, "bold")
            self.font_title = ("Arial", 18, "bold")
            self.font_status = ("Arial", 17, "bold")
            self.font_middle = ("Arial", 32, "bold")
            self.font_big = ("Arial", 22, "bold")
            self.font_button = ("Arial", 28, "bold")
            self.font_small_button = ("Arial", 17, "bold")
            self.pad = 6
            self.bottom_ipady = 12

    def force_fullscreen(self):
        try:
            self.root.update_idletasks()
            display_w = self.root.winfo_screenwidth()
            display_h = self.root.winfo_screenheight()
            self.screen_w = min(display_w, TOUCHSCREEN_WIDTH)
            self.screen_h = min(display_h, TOUCHSCREEN_HEIGHT)
            self.root.overrideredirect(True)
            # A remote/headless output may advertise 1920x1080 even though the
            # installed DSI touchscreen is 800x480. On that larger virtual
            # desktop, Tk fullscreen/zoom would expand the UI off the panel.
            self.root.attributes(
                "-fullscreen",
                display_w <= TOUCHSCREEN_WIDTH and display_h <= TOUCHSCREEN_HEIGHT
            )
            self.root.geometry(f"{self.screen_w}x{self.screen_h}+0+0")
            self.root.attributes("-topmost", True)
            self.root.lift()
            self.root.focus_force()
        except Exception:
            pass

    def build_ui(self):
        p = self.pad

        self.root.grid_rowconfigure(0, weight=0)
        self.root.grid_rowconfigure(1, weight=0)
        self.root.grid_rowconfigure(2, weight=1)
        self.root.grid_rowconfigure(3, weight=0)
        self.root.grid_columnconfigure(0, weight=1)

        # ---------- TOP BAR ----------
        self.top_bar = tk.Frame(self.root, bg="#eeeeee")
        self.top_bar.grid(row=0, column=0, sticky="ew", padx=p, pady=(2, 1))
        self.top_bar.grid_columnconfigure(0, weight=1)

        self.clock_label = tk.Label(
            self.top_bar,
            text="",
            font=self.font_clock,
            bg="#eeeeee",
            fg="black"
        )
        self.clock_label.grid(row=0, column=0, sticky="ew")

        self.close_button = tk.Button(
            self.top_bar,
            text="Close App",
            font=self.font_small_button,
            width=12,
            height=1,
            command=self.close_app
        )
        self.close_button.grid(row=0, column=1, sticky="e", padx=(p, 0))

        # ---------- STATUS BAR ----------
        self.status_box = tk.Frame(
            self.root,
            bg="white",
            bd=2,
            relief="groove"
        )
        self.status_box.grid(row=1, column=0, sticky="ew", padx=p, pady=(1, 3))
        self.status_box.grid_columnconfigure(0, weight=0)
        self.status_box.grid_columnconfigure(1, weight=1)
        self.status_box.grid_columnconfigure(2, weight=0)

        self.usb_frame = tk.Frame(self.status_box, bg="white")
        self.usb_frame.grid(row=0, column=0, sticky="nsew", padx=p, pady=p)

        self.usb_light = tk.Canvas(
            self.usb_frame,
            width=28,
            height=28,
            bg="white",
            highlightthickness=0
        )
        self.usb_light.pack(side="left", padx=(0, p))

        self.usb_label = tk.Label(
            self.usb_frame,
            text="USB Drive",
            font=self.font_status,
            bg="white"
        )
        self.usb_label.pack(side="left")

        self.mic_frame = tk.Frame(self.status_box, bg="white")
        self.mic_frame.grid(row=0, column=1, sticky="nsew", padx=p, pady=p)

        self.mic_buttons = []
        for mic_index in range(DISPLAY_MIC_COUNT):
            button = tk.Button(
                self.mic_frame,
                text=f"MIC {mic_index + 1}\nTAP TO NAME",
                font=("Arial", 10, "bold"),
                bg="#dddddd",
                fg="black",
                activebackground="#eeeeee",
                relief="raised",
                bd=3,
                command=lambda index=mic_index: self.open_mic_name_dialog(index),
            )
            button.pack(side="left", fill="both", expand=True, padx=2)
            self.mic_buttons.append(button)

        self.drive_buttons = tk.Frame(self.status_box, bg="white")
        self.drive_buttons.grid(row=0, column=2, sticky="e", padx=p, pady=p)

        self.format_button = tk.Button(
            self.drive_buttons,
            text="Format",
            font=self.font_small_button,
            width=8,
            command=self.format_drive
        )
        self.format_button.pack(side="left", padx=(0, p))

        self.eject_button = tk.Button(
            self.drive_buttons,
            text="Eject",
            font=self.font_small_button,
            width=8,
            command=self.eject_drive
        )
        self.eject_button.pack(side="left")

        # ---------- CENTER INFO ----------
        self.info_box = tk.Frame(
            self.root,
            bg="white",
            bd=2,
            relief="groove"
        )
        self.info_box.grid(row=2, column=0, sticky="nsew", padx=p, pady=(0, 3))
        self.info_box.grid_rowconfigure(0, weight=1)
        self.info_box.grid_columnconfigure(0, weight=0)
        self.info_box.grid_columnconfigure(1, weight=1)

        # Keep the camera square within the middle panel, leaving the top
        # status strip and bottom recording controls at their original size.
        self.camera_size = min(250, max(180, self.screen_h - 215))
        self.camera_box = tk.Frame(
            self.info_box, width=self.camera_size, height=self.camera_size,
            bg="black", bd=0, highlightthickness=0
        )
        self.camera_box.grid(row=0, column=0, padx=(p + 2, p), pady=p)
        self.camera_box.grid_propagate(False)
        self.camera_label = tk.Label(
            self.camera_box, text="camera not connected", bg="black", fg="white",
            font=("Arial", 14, "bold"), justify="center",
            wraplength=self.camera_size - 24
        )
        self.camera_label.place(x=0, y=0, width=self.camera_size, height=self.camera_size)

        self.info_text_box = tk.Frame(self.info_box, bg="white")
        self.info_text_box.grid(row=0, column=1, sticky="nsew", padx=(0, p))
        self.info_text_box.grid_rowconfigure(0, weight=1)
        self.info_text_box.grid_rowconfigure(1, weight=1)
        self.info_text_box.grid_rowconfigure(2, weight=2)
        self.info_text_box.grid_columnconfigure(0, weight=1)
        text_wrap = max(250, self.screen_w - self.camera_size - 42)

        self.drive_status_label = tk.Label(
            self.info_text_box,
            text="Checking system...",
            font=self.font_middle,
            bg="white",
            fg="black",
            justify="center",
            wraplength=text_wrap
        )
        self.drive_status_label.grid(row=0, column=0, sticky="nsew", padx=p, pady=(p, 0))

        self.available_time_label = tk.Label(
            self.info_text_box,
            text="Available recording time: checking...",
            font=("Arial", 13, "bold") if self.screen_h <= 480 else self.font_status,
            bg="white",
            fg="black",
            justify="center",
            wraplength=text_wrap
        )
        self.available_time_label.grid(row=1, column=0, sticky="nsew", padx=p)

        self.record_status_label = tk.Label(
            self.info_text_box,
            text="Ready",
            font=self.font_big,
            bg="white",
            fg="black",
            justify="center",
            wraplength=text_wrap
        )
        self.record_status_label.grid(row=2, column=0, sticky="nsew", padx=p, pady=(0, p))

        # ---------- BOTTOM RECORD BUTTONS ----------
        self.bottom_bar = tk.Frame(self.root, bg="#eeeeee")
        self.bottom_bar.grid(row=3, column=0, sticky="ew", padx=p, pady=(0, 2))
        self.bottom_bar.grid_columnconfigure(0, weight=1)
        self.bottom_bar.grid_columnconfigure(1, weight=1)

        self.start_button = tk.Button(
            self.bottom_bar,
            text="START RECORDING",
            font=self.font_button,
            bg="#2e7d32",
            fg="white",
            activebackground="#1b5e20",
            activeforeground="white",
            command=self.start_recording
        )
        self.start_button.grid(row=0, column=0, sticky="nsew", padx=(0, p // 2), ipady=self.bottom_ipady)

        self.stop_button = tk.Button(
            self.bottom_bar,
            text="STOP",
            font=self.font_button,
            bg="#c62828",
            fg="white",
            activebackground="#8e0000",
            activeforeground="white",
            command=self.stop_recording
        )
        self.stop_button.grid(row=0, column=1, sticky="nsew", padx=(p // 2, 0), ipady=self.bottom_ipady)

    def queue_camera_frame(self, frame, status=None):
        with self.camera_frame_lock:
            self.camera_latest_frame = frame
            self.camera_latest_frame_time = time.monotonic() if frame is not None else 0
        if status != self.camera_state:
            self.camera_state = status
            if status:
                try:
                    STATE_DIR.mkdir(parents=True, exist_ok=True)
                    with (STATE_DIR / "camera_diagnostics.log").open("a", encoding="utf-8") as log:
                        log.write(f"{datetime.now().isoformat(timespec='seconds')} {status.replace(chr(10), ' ')}\n")
                except OSError:
                    pass
        try:
            self.camera_frames.put_nowait((frame, status))
        except queue.Full:
            try:
                self.camera_frames.get_nowait()
            except queue.Empty:
                pass
            self.camera_frames.put_nowait((frame, status))

    def camera_worker(self):
        while not self.camera_stop_event.is_set():
            devices = sorted(glob.glob(
                "/dev/v4l/by-id/usb-GroupGets_PureThermal*video-index0"
            ))
            if not devices:
                self.queue_camera_frame(None, "camera not connected")
                self.camera_stop_event.wait(1)
                continue

            proc = None
            try:
                self.queue_camera_frame(None, "camera detected\nconnecting...")
                proc = subprocess.Popen(
                    ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "v4l2",
                     "-input_format", "uyvy422", "-video_size", "160x120",
                     "-framerate", "9", "-i", devices[0], "-pix_fmt", "rgb24",
                     "-f", "rawvideo", "-"],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, bufsize=0,
                )
                self.camera_process = proc
                pending = bytearray()
                last_frame = time.monotonic()

                while not self.camera_stop_event.is_set() and proc.poll() is None:
                    ready, _, _ = select.select([proc.stdout], [], [], 0.5)
                    if ready:
                        chunk = os.read(proc.stdout.fileno(), CAMERA_FRAME_BYTES)
                        if not chunk:
                            break
                        pending.extend(chunk)
                        while len(pending) >= CAMERA_FRAME_BYTES:
                            self.queue_camera_frame(bytes(pending[:CAMERA_FRAME_BYTES]))
                            del pending[:CAMERA_FRAME_BYTES]
                            last_frame = time.monotonic()
                    if time.monotonic() - last_frame > 5:
                        self.queue_camera_frame(None, "camera detected\nno video — retrying")
                        break
            except Exception as exc:
                self.queue_camera_frame(None, "camera detected\nstream error — retrying")
                self.log_event(f"Thermal camera stream error: {exc}")
            finally:
                if proc is not None:
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=1)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            try:
                                proc.wait(timeout=1)
                            except subprocess.TimeoutExpired:
                                pass
                    proc.stdout.close()
                self.camera_process = None
                if not self.camera_stop_event.is_set():
                    self.queue_camera_frame(None, "camera detected\nno video — retrying")

            self.camera_stop_event.wait(2)

    def update_camera_view(self):
        latest = None
        received = False
        try:
            while True:
                latest = self.camera_frames.get_nowait()
                received = True
        except queue.Empty:
            pass

        if received:
            frame, status = latest
            if frame is None:
                self.camera_label.config(image="", text=status or "camera not connected")
                self.camera_label.image_ref = None
            else:
                image = Image.frombytes(
                    "RGB", (CAMERA_WIDTH, CAMERA_HEIGHT), frame
                )
                # Crop the center of the 4:3 sensor image to fill the square.
                image = image.crop((20, 0, 140, CAMERA_HEIGHT))
                image = image.resize(
                    (self.camera_size, self.camera_size), Image.BILINEAR
                )
                photo = ImageTk.PhotoImage(image)
                self.camera_label.config(image=photo, text="")
                self.camera_label.image_ref = photo
                self.camera_last_frame = time.monotonic()

        # A stalled stream must never leave its last image looking live.
        if self.camera_last_frame and time.monotonic() - self.camera_last_frame > 5:
            self.camera_last_frame = 0
            self.camera_label.config(image="", text="camera detected\nno video — retrying")
            self.camera_label.image_ref = None

        if not self.camera_stop_event.is_set():
            self.root.after(80, self.update_camera_view)

    def make_recording_video_frame(self, clock_font, warning_font):
        with self.camera_frame_lock:
            frame = self.camera_latest_frame
            frame_time = self.camera_latest_frame_time
        if frame is not None and time.monotonic() - frame_time <= 3:
            image = Image.frombytes("RGB", (CAMERA_WIDTH, CAMERA_HEIGHT), frame)
            image = image.crop((20, 0, 140, CAMERA_HEIGHT))
            image = image.resize((VIDEO_SIZE, VIDEO_SIZE), Image.BILINEAR)
            camera_live = True
        else:
            image = Image.new("RGB", (VIDEO_SIZE, VIDEO_SIZE), "black")
            camera_live = False

        draw = ImageDraw.Draw(image)
        if not camera_live:
            warning = "CAMERA FEED LOST"
            box = draw.textbbox((0, 0), warning, font=warning_font)
            draw.text(((VIDEO_SIZE - (box[2] - box[0])) // 2, VIDEO_SIZE // 2 - 12),
                      warning, font=warning_font, fill="white")

        date_text, clock_text, elapsed_text = video_overlay_strings(
            self.recording_start_monotonic, datetime.now(), time.monotonic()
        )
        elapsed_label = "Elapsed"
        elapsed_box = draw.textbbox((0, 0), elapsed_text, font=clock_font)
        label_box = draw.textbbox((0, 0), elapsed_label, font=clock_font)
        draw.text((8, 7), date_text, font=clock_font, fill="white",
                  stroke_width=1, stroke_fill="black")
        draw.text((8, 22), clock_text, font=clock_font, fill="white",
                  stroke_width=1, stroke_fill="black")
        draw.text((VIDEO_SIZE - (label_box[2] - label_box[0]) - 8, 7),
                  elapsed_label, font=clock_font, fill="white",
                  stroke_width=1, stroke_fill="black")
        draw.text((VIDEO_SIZE - (elapsed_box[2] - elapsed_box[0]) - 8, 22),
                  elapsed_text, font=clock_font, fill="white",
                  stroke_width=1, stroke_fill="black")
        return image.tobytes(), camera_live

    def video_record_worker(self):
        proc = None
        last_camera_live = None
        try:
            font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
            if not Path(font_path).exists():
                font_path = "/System/Library/Fonts/Supplemental/Arial Bold.ttf"
            clock_font = ImageFont.truetype(font_path, 10)
            warning_font = ImageFont.truetype(font_path, 19)
            max_frames = getattr(self, "video_segment_max_frames", VIDEO_FPS * VIDEO_SEGMENT_SECONDS)
            segment_number = 1
            while self.recording:
                if segment_number > 1:
                    self.video_path = camera_segment_path(
                        self.session_folder, segment_number, datetime.now()
                    )
                segment_path = self.video_path
                cmd = [
                    "ffmpeg", "-hide_banner", "-loglevel", "error", "-n",
                    "-f", "rawvideo", "-pixel_format", "rgb24",
                    "-video_size", f"{VIDEO_SIZE}x{VIDEO_SIZE}",
                    "-framerate", str(VIDEO_FPS), "-i", "pipe:0",
                    "-an", "-c:v", "libx264", "-preset", "ultrafast",
                    "-crf", "23", "-pix_fmt", "yuv420p",
                    "-movflags", "+faststart", str(segment_path),
                ]
                proc = subprocess.Popen(
                    cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE
                )
                self.video_process = proc
                self.log_event(f"Camera video segment {segment_number:02d} started: {segment_path}")
                next_frame = time.monotonic()
                frame_count = 0
                while self.recording and proc.poll() is None and frame_count < max_frames:
                    frame_bytes, camera_live = self.make_recording_video_frame(
                        clock_font, warning_font
                    )
                    if camera_live != last_camera_live:
                        self.log_event("Camera video feed live." if camera_live else
                                       "WARNING: Camera video feed lost; recording black frames until recovery.")
                        last_camera_live = camera_live
                    proc.stdin.write(frame_bytes)
                    frame_count += 1
                    next_frame += 1 / VIDEO_FPS
                    delay = next_frame - time.monotonic()
                    if delay > 0:
                        time.sleep(delay)
                    elif delay < -1:
                        next_frame = time.monotonic()

                proc.stdin.close()
                proc.stdin = None
                try:
                    proc.wait(timeout=120)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
                    raise RuntimeError(f"Video segment {segment_number:02d} did not finish saving")
                error_output = proc.stderr.read().decode("utf-8", errors="replace").strip()
                if proc.returncode != 0:
                    raise RuntimeError(f"Video encoder exited {proc.returncode}: {error_output}")
                if not segment_path.exists() or segment_path.stat().st_size < 1000:
                    raise RuntimeError(f"Camera video segment is missing or empty: {segment_path}")
                probe = subprocess.run(
                    ["ffprobe", "-v", "error", "-show_entries", "format=duration",
                     "-of", "default=noprint_wrappers=1:nokey=1", str(segment_path)],
                    capture_output=True, text=True, timeout=20, check=True
                )
                duration = float(probe.stdout.strip())
                if duration > VIDEO_SEGMENT_SECONDS + 1 / VIDEO_FPS:
                    raise RuntimeError(f"Camera video segment exceeds 30 minutes: {segment_path}")
                self.session_files.append(str(segment_path))
                self.log_event(
                    f"Camera video segment {segment_number:02d} saved: {segment_path} "
                    f"({segment_path.stat().st_size} bytes, {duration:.1f} seconds)"
                )
                proc.stderr.close()
                proc = None
                self.video_process = None
                segment_number += 1
        except Exception as exc:
            self.video_error = str(exc)
            self.log_event(f"WARNING: Camera video recording failed; audio recording continues: {exc}")
        finally:
            self.video_process = None
            if proc is not None:
                if proc.poll() is None:
                    proc.kill()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        pass
                if proc.stderr is not None:
                    proc.stderr.close()

    def clock_loop(self):
        now = datetime.now().strftime("%a %b %d, %Y   %H:%M:%S")
        self.clock_label.config(text=now)
        self.root.after(1000, self.clock_loop)

    def record_timer_loop(self):
        """Update recording elapsed-time display without depending on wall-clock time."""
        try:
            if self.recording:
                start = getattr(self, "recording_start_monotonic", None)
                if start is None:
                    self.recording_start_monotonic = time.monotonic()
                    start = self.recording_start_monotonic

                elapsed = int(time.monotonic() - start)
                self.record_status_label.config(
                    text=f"Recording\nElapsed: {self.format_seconds(elapsed)}",
                    fg="#1b5e20"
                )
        except Exception as e:
            try:
                self.log_event(f"record_timer_loop error: {e}")
            except Exception:
                pass

        self.root.after(1000, self.record_timer_loop)

    def set_light(self, canvas, good):
        canvas.delete("all")
        color = "#00c853" if good else "#d50000"
        canvas.create_oval(4, 4, 24, 24, fill=color, outline="black", width=1)

    def run_command(self, cmd):
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                check=False
            )
            return result.returncode, result.stdout.strip(), result.stderr.strip()
        except Exception as e:
            return 1, "", str(e)

    def sanitize_mic_name(self, name):
        """Return a short, filesystem-safe mouse identifier."""
        value = re.sub(r"[^A-Za-z0-9._-]+", "_", str(name).strip())
        value = re.sub(r"_+", "_", value).strip("._-")
        return value[:32]

    def refresh_mic_buttons(self):
        connected_count = len(self.alsa_devices)
        for index, button in enumerate(self.mic_buttons):
            connected = index < connected_count
            name = self.mic_names[index] or "TAP TO NAME"
            button.config(
                text=f"MIC {index + 1}\n{name}",
                bg="#86d993" if connected else "#f2a0a0",
                activebackground="#a8e8b1" if connected else "#f7bcbc",
                state="disabled" if self.recording else "normal",
            )

    def open_mic_name_dialog(self, mic_index):
        if self.recording:
            self.record_status_label.config(
                text="Stop recording before changing a microphone name",
                fg="#d50000",
            )
            return
        if self.mic_name_dialog is not None:
            return

        dialog = tk.Frame(
            self.root, bg="#f5f5f5", bd=5, relief="raised",
            highlightbackground="#333333", highlightthickness=2,
        )
        self.mic_name_dialog = dialog
        width = min(760, max(600, self.screen_w - 30))
        height = min(450, max(400, self.screen_h - 20))
        x = max(0, (self.screen_w - width) // 2)
        y = max(0, (self.screen_h - height) // 2)
        dialog.place(x=x, y=y, width=width, height=height)
        dialog.tkraise()

        tk.Label(
            dialog,
            text=f"NAME MIC {mic_index + 1} / MOUSE",
            font=("Arial", 18, "bold"), bg="#f5f5f5", fg="black",
        ).pack(pady=(8, 3))

        entry = tk.Entry(
            dialog, font=("Arial", 20, "bold"), justify="center",
            relief="sunken", bd=3,
        )
        entry.pack(fill="x", padx=30, pady=(2, 7), ipady=5)
        entry.insert(0, self.mic_names[mic_index])
        entry.selection_range(0, "end")
        entry.focus_set()

        keyboard = tk.Frame(dialog, bg="#f5f5f5")
        keyboard.pack(fill="both", expand=True, padx=12)

        def type_key(character):
            entry.insert("insert", character)

        def backspace():
            if entry.selection_present():
                entry.delete("sel.first", "sel.last")
            else:
                position = entry.index("insert")
                if position > 0:
                    entry.delete(position - 1)

        key_rows = ("1234567890", "QWERTYUIOP", "ASDFGHJKL", "ZXCVBNM")
        for row_number, characters in enumerate(key_rows):
            row = tk.Frame(keyboard, bg="#f5f5f5")
            row.pack(expand=True)
            for character in characters:
                tk.Button(
                    row, text=character, font=("Arial", 12, "bold"),
                    width=4, command=lambda char=character: type_key(char),
                ).pack(side="left", padx=1, pady=1, ipady=2)

        actions = tk.Frame(dialog, bg="#f5f5f5")
        actions.pack(fill="x", padx=16, pady=(4, 8))

        def close_dialog():
            try:
                dialog.destroy()
            finally:
                self.mic_name_dialog = None

        def save_name():
            safe_name = self.sanitize_mic_name(entry.get())
            self.mic_names[mic_index] = safe_name
            self.refresh_mic_buttons()
            self.record_status_label.config(
                text=(f"Mic {mic_index + 1} named {safe_name}"
                      if safe_name else f"Mic {mic_index + 1} name cleared"),
                fg="#1b5e20" if safe_name else "black",
            )
            close_dialog()

        tk.Button(
            actions, text="SPACE", font=("Arial", 12, "bold"),
            command=lambda: type_key("_"),
        ).pack(side="left", fill="x", expand=True, padx=3, ipady=4)
        tk.Button(
            actions, text="⌫", font=("Arial", 15, "bold"), command=backspace,
        ).pack(side="left", fill="x", expand=True, padx=3, ipady=2)
        tk.Button(
            actions, text="CLEAR", font=("Arial", 12, "bold"),
            command=lambda: entry.delete(0, "end"),
        ).pack(side="left", fill="x", expand=True, padx=3, ipady=4)
        tk.Button(
            actions, text="CANCEL", font=("Arial", 12, "bold"),
            command=close_dialog,
        ).pack(side="left", fill="x", expand=True, padx=3, ipady=4)
        tk.Button(
            actions, text="SAVE", font=("Arial", 12, "bold"),
            bg="#2e7d32", fg="white", command=save_name,
        ).pack(side="left", fill="x", expand=True, padx=3, ipady=4)

        entry.bind("<Return>", lambda event: save_name())
        entry.bind("<Escape>", lambda event: close_dialog())

    def refresh_status_loop(self):
        self.usb_info = self.find_usb_drive()
        self.mic_ok = self.check_microphone()

        if self.usb_info and self.usb_info.get("mountpoint"):
            self.usb_ejected = False

        usb_good = self.usb_info is not None and self.usb_info.get("formatted_ok", False)

        self.set_light(self.usb_light, usb_good)
        self.refresh_mic_buttons()

        self.update_drive_status()
        self.update_record_buttons()

        self.root.after(3000, self.refresh_status_loop)

    def check_microphone(self):
        # Keep the session's device list frozen while recording. ALSA card
        # numbers can move when a USB device is unplugged or reconnected.
        if self.recording:
            return bool(self.alsa_devices)

        self.alsa_device = None
        self.alsa_devices = []

        code, out, err = self.run_command(["arecord", "-l"])
        if code != 0:
            return False

        for line in out.splitlines():
            lower = line.lower()
            if any(term.lower() in lower for term in MIC_SEARCH_TERMS):
                m = re.search(
                    r"card\s+(\d+):\s*([^\s\[]+).*device\s+(\d+):",
                    line,
                    re.IGNORECASE,
                )
                if m:
                    card_num, card_id, dev_num = m.groups()
                    # CARD=<id> is more stable than a numeric card index.
                    device = {
                        "card_number": int(card_num),
                        "card_id": card_id,
                        "device_number": int(dev_num),
                        "alsa_device": f"plughw:CARD={card_id},DEV={dev_num}",
                        "hardware_path": str(
                            Path(f"/sys/class/sound/card{card_num}/device").resolve()
                        ),
                        "description": line.strip(),
                    }
                    if device["alsa_device"] not in {
                        item["alsa_device"] for item in self.alsa_devices
                    }:
                        self.alsa_devices.append(device)

        self.alsa_devices.sort(
            key=lambda item: (
                item.get("hardware_path", ""), item["card_number"],
                item["device_number"],
            )
        )
        if self.alsa_devices:
            self.alsa_device = self.alsa_devices[0]["alsa_device"]
        return bool(self.alsa_devices)

    def find_usb_drive(self):
        code, out, err = self.run_command([
            "lsblk",
            "-J",
            "-b",
            "-o",
            "NAME,PATH,MOUNTPOINT,MOUNTPOINTS,FSTYPE,TRAN,RM,LABEL,SIZE"
        ])

        if code != 0 or not out:
            return None

        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            return None

        candidates = []
        protected_mounts = {"/", "/boot", "/boot/firmware"}

        for disk in data.get("blockdevices", []):
            disk_path = disk.get("path")
            tran = disk.get("tran")
            rm = disk.get("rm")
            children = disk.get("children", [])

            is_usb_disk = tran == "usb" or rm is True

            if not is_usb_disk:
                continue

            devices = [disk]
            for device in devices:
                devices.extend(device.get("children", []))
            if any(
                protected_mounts.intersection(device.get("mountpoints") or [])
                or device.get("mountpoint") in protected_mounts
                for device in devices
            ):
                continue

            for part in children:
                mountpoint = part.get("mountpoint")
                fstype = part.get("fstype")
                label = part.get("label")
                path = part.get("path")

                candidates.append({
                    "disk_path": disk_path,
                    "part_path": path,
                    "format_target": path,
                    "size_bytes": int(part.get("size") or 0),
                    "mountpoint": mountpoint,
                    "fstype": fstype,
                    "label": label,
                    "formatted_ok": (
                        fstype in GOOD_USB_FILESYSTEMS and bool(mountpoint)
                    ),
                })

            # Keep an unpartitioned USB disk selectable so the format helper can
            # create its first partition.
            if not children:
                candidates.append({
                    "disk_path": disk_path,
                    "part_path": None,
                    "format_target": disk_path,
                    "size_bytes": int(disk.get("size") or 0),
                    "mountpoint": None,
                    "fstype": None,
                    "label": None,
                    "formatted_ok": False,
                })

        candidates.sort(key=lambda item: item["size_bytes"], reverse=True)
        for c in candidates:
            if c.get("label") == PREFERRED_USB_LABEL:
                return c

        if candidates:
            return candidates[0]

        return None

    def update_drive_status(self):
        if self.usb_ejected and (
            self.usb_info is None or not self.usb_info.get("mountpoint")
        ):
            self.drive_status_label.config(text="USB drive ejected", fg="#1b5e20")
            self.available_time_label.config(text="Safe to remove", fg="#1b5e20")
            return

        if self.usb_info is None:
            self.drive_status_label.config(
                text="USB drive not found",
                fg="#d50000"
            )
            self.available_time_label.config(
                text="Available recording time: unavailable",
                fg="#d50000"
            )
            return

        if not self.usb_info.get("formatted_ok", False):
            status = "USB drive needs formatting" if FORMAT_HELPER.is_file() else "Connect a mounted exFAT USB drive"
            self.drive_status_label.config(
                text=status,
                fg="#d50000"
            )
            self.available_time_label.config(
                text="Available recording time: unavailable",
                fg="#d50000"
            )
            return

        try:
            usage = shutil.disk_usage(self.usb_info["mountpoint"])
            free_bytes = usage.free
            usable_bytes = free_bytes * 0.95
            available_by_mic_count = {
                mic_count: format_available_hours(
                    int(usable_bytes / (BYTES_PER_SECOND * mic_count))
                )
                for mic_count in (1, 2, 3)
            }

            self.drive_status_label.config(
                text="USB drive ready",
                fg="#1b5e20"
            )
            self.available_time_label.config(
                text=(
                    f"1 mic: {available_by_mic_count[1]}  |  "
                    f"2 mics: {available_by_mic_count[2]}  |  "
                    f"3 mics: {available_by_mic_count[3]}"
                ),
                fg="#1b5e20"
            )
        except Exception:
            self.drive_status_label.config(
                text="USB drive error",
                fg="#d50000"
            )
            self.available_time_label.config(
                text="Available recording time: unavailable",
                fg="#d50000"
            )

    def update_record_buttons(self):
        usb_good = self.usb_info is not None and self.usb_info.get("formatted_ok", False)
        self.refresh_mic_buttons()

        if self.recording:
            self.start_button.config(state="disabled")
            self.stop_button.config(state="normal")
            self.format_button.config(state="disabled")
            self.eject_button.config(state="disabled")
            return

        if self.format_in_progress:
            self.start_button.config(state="disabled")
            self.stop_button.config(state="disabled")
            self.format_button.config(state="disabled")
            self.eject_button.config(state="disabled")
            return

        self.stop_button.config(state="disabled")

        if self.usb_info is not None:
            self.eject_button.config(state="normal")
            self.format_button.config(state="normal" if FORMAT_HELPER.is_file() else "disabled")
        else:
            self.eject_button.config(state="disabled")
            self.format_button.config(state="disabled")

        if self.mic_ok and usb_good:
            self.start_button.config(state="normal")
        else:
            self.start_button.config(state="disabled")

    def format_drive(self):
        if not FORMAT_HELPER.is_file():
            self.record_status_label.config(text="Format the USB drive as exFAT on a computer", fg="#d50000")
            return

        usb = self.find_usb_drive()

        if usb is None:
            self.record_status_label.config(text="No USB drive to format", fg="#d50000")
            return

        if self.recording:
            self.record_status_label.config(text="Stop recording before formatting", fg="#d50000")
            return

        format_target = usb.get("format_target") or usb.get("disk_path")
        if not format_target:
            self.record_status_label.config(text="Could not identify USB drive", fg="#d50000")
            return

        if self.format_confirmation is not None:
            try:
                self.format_confirmation.tkraise()
            except Exception:
                self.format_confirmation = None
            return

        self.show_format_confirmation(usb, format_target)

    def show_format_confirmation(self, usb, format_target):
        # Use an in-window overlay instead of a Toplevel/grab pair. Pointer
        # grabs on the Pi's XWayland touchscreen can display the dialog while
        # silently swallowing all button taps.
        dialog = tk.Frame(
            self.root,
            bg="white",
            bd=3,
            relief="raised",
            highlightbackground="#555555",
            highlightthickness=2
        )
        self.format_confirmation = dialog
        self.format_confirmation_deadline = time.monotonic() + 5

        width = min(560, max(420, self.screen_w - 80))
        height = min(300, max(240, self.screen_h - 120))
        x = max(0, (self.screen_w - width) // 2)
        y = max(0, (self.screen_h - height) // 2)
        dialog.place(x=x, y=y, width=width, height=height)
        dialog.pack_propagate(False)
        dialog.tkraise()

        tk.Label(
            dialog,
            text="CONFIRM FORMATTING",
            font=self.font_button,
            bg="white",
            fg="#c62828"
        ).pack(pady=(24, 8))

        tk.Label(
            dialog,
            text="All data on the USB drive will be lost.",
            font=self.font_status,
            bg="white",
            fg="black",
            wraplength=width - 40
        ).pack(pady=8)

        tk.Label(
            dialog,
            text="Press FORMAT again within 5 seconds to continue.",
            font=self.font_small_button,
            bg="white",
            fg="#b26a00",
            wraplength=width - 40
        ).pack(pady=8)

        buttons = tk.Frame(dialog, bg="white")
        buttons.pack(side="bottom", fill="x", padx=24, pady=24)
        buttons.grid_columnconfigure(0, weight=1)
        buttons.grid_columnconfigure(1, weight=1)

        tk.Button(
            buttons,
            text="FORMAT",
            font=self.font_small_button,
            bg="#c62828",
            fg="white",
            activebackground="#8e0000",
            activeforeground="white",
            command=lambda: self.confirm_format_drive(usb, format_target)
        ).grid(row=0, column=0, sticky="nsew", padx=(0, 10), ipady=8)

        tk.Button(
            buttons,
            text="CANCEL",
            font=self.font_small_button,
            command=self.cancel_format_confirmation
        ).grid(row=0, column=1, sticky="nsew", padx=(10, 0), ipady=8)

        dialog.after(5000, self.expire_format_confirmation)

    def expire_format_confirmation(self):
        if self.format_confirmation is not None:
            self.cancel_format_confirmation("Format confirmation expired")

    def cancel_format_confirmation(self, status_text="Formatting canceled"):
        dialog = self.format_confirmation
        self.format_confirmation = None
        self.format_confirmation_deadline = 0
        if dialog is not None:
            try:
                dialog.destroy()
            except Exception:
                pass
        self.record_status_label.config(text=status_text, fg="#b26a00")

    def confirm_format_drive(self, usb, format_target):
        if time.monotonic() > self.format_confirmation_deadline:
            self.cancel_format_confirmation("Format confirmation expired")
            return

        current = self.find_usb_drive()
        if current is None or current.get("disk_path") != usb.get("disk_path"):
            self.cancel_format_confirmation("USB drive changed; formatting canceled")
            return

        dialog = self.format_confirmation
        self.format_confirmation = None
        self.format_confirmation_deadline = 0
        if dialog is not None:
            try:
                dialog.destroy()
            except Exception:
                pass

        self.format_in_progress = True
        self.update_record_buttons()
        self.record_status_label.config(
            text="Formatting USB drive...\nDo not remove it.",
            fg="#b26a00"
        )
        self.root.update_idletasks()

        threading.Thread(
            target=self.format_drive_worker,
            args=(usb.get("disk_path"), format_target),
            daemon=True
        ).start()

    def format_drive_worker(self, disk_path, format_target):
        code, out, err = self.run_command([
            "sudo",
            "-n",
            str(FORMAT_HELPER),
            format_target
        ])

        verified = False
        verification_error = ""
        if code == 0:
            verified, verification_error = self.verify_formatted_drive(disk_path)

        def finish():
            self.format_in_progress = False
            if code == 0 and verified:
                self.record_status_label.config(
                    text="Format complete and verified",
                    fg="#1b5e20"
                )
            elif code == 0:
                self.record_status_label.config(
                    text=f"Format verification failed: {verification_error}",
                    fg="#d50000"
                )
            else:
                detail = err or out or "Unknown error"
                self.record_status_label.config(
                    text=f"Format failed: {detail}",
                    fg="#d50000"
                )
            self.refresh_status_loop()

        self.root.after(0, finish)

    def verify_formatted_drive(self, disk_path):
        code, out, err = self.run_command([
            "lsblk",
            "-J",
            "-o",
            "NAME,PATH,TYPE,MOUNTPOINT,FSTYPE,LABEL"
        ])
        if code != 0:
            return False, err or "Could not inspect the formatted drive"

        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            return False, "Could not read the formatted drive information"

        for disk in data.get("blockdevices", []):
            if disk.get("path") != disk_path:
                continue
            for part in disk.get("children", []):
                if (
                    part.get("fstype") == "exfat"
                    and part.get("label") == PREFERRED_USB_LABEL
                    and part.get("mountpoint")
                ):
                    return True, ""
            return False, "Expected exFAT filesystem, label, or mount is missing"

        return False, "USB drive disappeared"

    def eject_drive(self):
        if self.eject_in_progress:
            return False
        usb = self.find_usb_drive()

        if usb is None:
            self.record_status_label.config(text="No USB drive to eject", fg="#d50000")
            return False

        if self.recording:
            self.record_status_label.config(text="Stop recording before ejecting", fg="#d50000")
            return False

        part_path = usb.get("part_path")

        if not part_path or not usb.get("mountpoint"):
            self.record_status_label.config(text="Could not identify USB drive", fg="#d50000")
            return False

        self.eject_in_progress = True
        self.record_status_label.config(text="Ejecting USB drive...", fg="#b26a00")
        self.root.update_idletasks()
        try:
            result = subprocess.run(
                ["udisksctl", "unmount", "--block-device", part_path, "--no-user-interaction"],
                capture_output=True, text=True, timeout=60, check=False
            )
            error = result.stderr.strip()
            code = result.returncode
        except (OSError, subprocess.TimeoutExpired) as exc:
            error = str(exc)
            code = 1
        finally:
            self.eject_in_progress = False

        mounted = self.run_command(["findmnt", "-n", "-S", part_path])[0] == 0
        self.log_event(f"Eject result: code={code}, mounted={mounted}, error={error or '[none]'}")
        if code == 0 and not mounted:
            disk_path = usb["disk_path"]
            mount_code, mountpoints, _ = self.run_command(
                ["lsblk", "-nr", "-o", "MOUNTPOINTS", disk_path]
            )
            self.usb_ejected = mount_code == 0 and not mountpoints.strip()
            if self.usb_ejected:
                self.record_status_label.config(text="USB safe to remove", fg="#1b5e20")
            else:
                self.record_status_label.config(text="USB volume unmounted. Check other volumes before removal.", fg="#b26a00")
            self.usb_info = self.find_usb_drive()
            self.set_light(self.usb_light, False)
            self.update_drive_status()
            self.update_record_buttons()
            return self.usb_ejected

        if "password" in error.lower() or "not authorized" in error.lower():
            message = "Eject needs admin setup"
        elif "busy" in error.lower():
            message = "Eject failed: drive busy"
        else:
            message = "Eject failed; drive still mounted"
        self.record_status_label.config(text=message, fg="#d50000")
        return False

    def log_event(self, message):
        if self.session_log_path is None:
            return

        try:
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
            with open(self.session_log_path, "a", encoding="utf-8") as f:
                f.write(f"[{timestamp}] {message}\n")
        except Exception:
            pass

    def command_text(self, cmd):
        return " ".join(str(x) for x in cmd)

    def get_command_output_for_log(self, cmd):
        code, out, err = self.run_command(cmd)
        return (
            f"$ {self.command_text(cmd)}\n"
            f"return_code={code}\n"
            f"stdout:\n{out if out else '[none]'}\n"
            f"stderr:\n{err if err else '[none]'}\n"
        )

    def write_session_log_header(self):
        if self.session_log_path is None:
            return

        try:
            with open(self.session_log_path, "w", encoding="utf-8") as f:
                f.write("USV RECORDING SESSION LOG\n")
                f.write("=========================\n\n")

                f.write("PROJECT INFORMATION\n")
                f.write("-------------------\n")
                f.write("Project: Mouse ultrasonic vocalization recording system\n")
                f.write("Purpose: Long-duration ultrasonic audio recording for mouse pup USV and birth-timing studies.\n")
                f.write("Created by: Scott Barnett, Ph.D.\n")
                f.write("Institution: University of Nevada, Reno\n")
                f.write("Validate performance before using for experimental data collection.\n\n")

                f.write("SESSION INFORMATION\n")
                f.write("-------------------\n")
                f.write(f"Session start local time: {datetime.now().isoformat(timespec='seconds')}\n")
                f.write(f"Session folder: {self.session_folder}\n")
                f.write(f"Session log path: {self.session_log_path}\n\n")

                f.write("RECORDING SETTINGS\n")
                f.write("------------------\n")
                f.write(f"Target sample rate: {TARGET_SAMPLE_RATE} Hz\n")
                f.write(f"Channels: {CHANNELS}\n")
                f.write("Sample format: S16_LE\n")
                f.write(f"Bytes per sample: {BYTES_PER_SAMPLE}\n")
                f.write(f"Estimated bytes per second per microphone: {BYTES_PER_SECOND}\n")
                f.write(f"Microphone count: {len(self.alsa_devices)}\n")
                f.write(f"Estimated total bytes per second: {BYTES_PER_SECOND * len(self.alsa_devices)}\n")
                f.write(f"Chunk duration: {CHUNK_SECONDS} seconds\n")
                f.write(f"Chunk duration: {self.format_seconds(CHUNK_SECONDS)}\n")
                f.write("Nominal WAV chunk size at 384 kHz mono 16-bit: approximately 230.4 MB per 5-minute segment, plus WAV header.\n")
                f.write("Chunk control: the app starts arecord without -d, then sends SIGINT at 5 minutes or when STOP is pressed.\n")
                f.write("Stop behavior: pressing STOP requests a stop; the recording worker sends SIGINT to arecord so the current partial WAV segment is finalized and kept.\n\n")

                f.write("DETECTED DEVICE STATUS AT SESSION START\n")
                f.write("---------------------------------------\n")
                f.write(f"Microphone detected by app: {self.mic_ok}\n")
                f.write(f"Detected ALSA recording devices: {self.alsa_devices}\n")
                f.write(f"USB info detected by app: {self.usb_info}\n\n")

                f.write("SYSTEM INFORMATION\n")
                f.write("------------------\n")
                f.write(f"Hostname: {platform.node()}\n")
                f.write(f"Platform: {platform.platform()}\n")
                f.write(f"Python version: {platform.python_version()}\n\n")

                f.write("COMMAND OUTPUT SNAPSHOTS\n")
                f.write("------------------------\n")
                f.write(self.get_command_output_for_log(["date"]))
                f.write("\n")
                f.write(self.get_command_output_for_log(["timedatectl"]))
                f.write("\n")
                f.write(self.get_command_output_for_log(["arecord", "-l"]))
                f.write("\n")
                if self.alsa_devices:
                    for mic_number, mic in enumerate(self.alsa_devices, 1):
                        f.write(f"Microphone {mic_number}: {mic}\n")
                        f.write(self.get_command_output_for_log(["arecord", "--dump-hw-params", "-D", mic["alsa_device"], "-f", "S16_LE", "-r", str(TARGET_SAMPLE_RATE), "-c", str(CHANNELS), "-d", "1", "/dev/null"]))
                else:
                    f.write("No ALSA device was detected, so hardware parameter dump was skipped.\n")
                f.write("\n")
                f.write(self.get_command_output_for_log(["lsblk", "-o", "NAME,PATH,MOUNTPOINT,FSTYPE,SIZE,TRAN,RM,LABEL"]))
                f.write("\n")
                f.write(self.get_command_output_for_log(["df", "-h"]))
                f.write("\n")
                f.write("EVENT LOG\n")
                f.write("---------\n")
        except Exception:
            pass

    def rfkill_soft_blocked(self, device_type):
        code, out, err = self.run_command(["rfkill", "-J"])
        if code != 0 or not out:
            self.log_event(f"Could not read rfkill state for {device_type}: {err}")
            return None

        try:
            data = json.loads(out)
            for dev in data.get("rfkilldevices", []):
                if dev.get("type") == device_type:
                    return bool(dev.get("soft"))
        except Exception as e:
            self.log_event(f"Could not parse rfkill state for {device_type}: {e}")

        return None

    def force_bluetooth_off(self):
        self.log_event("Ensuring Bluetooth is OFF.")
        code, out, err = self.run_command(["rfkill", "block", "bluetooth"])
        self.log_event(
            f"rfkill block bluetooth return_code={code}; "
            f"stdout={out if out else '[none]'}; "
            f"stderr={err if err else '[none]'}"
        )

    def wifi_off_for_recording(self):
        self.log_event("Turning Wi-Fi OFF for active recording.")
        code, out, err = self.run_command(["rfkill", "block", "wifi"])
        self.log_event(
            f"rfkill block wifi return_code={code}; "
            f"stdout={out if out else '[none]'}; "
            f"stderr={err if err else '[none]'}"
        )

        code, out, err = self.run_command(["nmcli", "radio", "wifi", "off"])
        self.log_event(
            f"nmcli radio wifi off return_code={code}; "
            f"stdout={out if out else '[none]'}; "
            f"stderr={err if err else '[none]'}"
        )

    def wifi_on_after_recording(self):
        self.log_event("Turning Wi-Fi ON after recording.")
        code, out, err = self.run_command(["rfkill", "unblock", "wifi"])
        self.log_event(
            f"rfkill unblock wifi return_code={code}; "
            f"stdout={out if out else '[none]'}; "
            f"stderr={err if err else '[none]'}"
        )

        code, out, err = self.run_command(["nmcli", "radio", "wifi", "on"])
        self.log_event(
            f"nmcli radio wifi on return_code={code}; "
            f"stdout={out if out else '[none]'}; "
            f"stderr={err if err else '[none]'}"
        )

        # Give NetworkManager a moment to reconnect.
        code, out, err = self.run_command(["bash", "-lc", "sleep 1; nmcli networking on"])
        self.log_event(
            f"nmcli networking on return_code={code}; "
            f"stdout={out if out else '[none]'}; "
            f"stderr={err if err else '[none]'}"
        )

    def suppress_desktop_notifications(self):
        if self.notifications_suppressed:
            return

        self.log_event("Suppressing desktop notifications during recording.")

        notification_processes = [
            "xfce4-notifyd",
            "notification-daemon",
            "lxqt-notificationd",
            "mako",
            "dunst",
        ]

        self.killed_notification_processes = []

        for proc_name in notification_processes:
            code, out, err = self.run_command(["pgrep", "-x", proc_name])
            if code == 0 and out:
                self.log_event(f"Found notification process {proc_name}: PID(s) {out}")
                kill_code, kill_out, kill_err = self.run_command(["pkill", "-x", proc_name])
                self.log_event(
                    f"pkill {proc_name} return_code={kill_code}; "
                    f"stdout={kill_out if kill_out else '[none]'}; "
                    f"stderr={kill_err if kill_err else '[none]'}"
                )
                self.killed_notification_processes.append(proc_name)

        self.notifications_suppressed = True
        self.log_event(f"Notification suppression active. Processes stopped: {self.killed_notification_processes}")

    def restore_desktop_notifications(self):
        if not self.notifications_suppressed:
            return

        self.log_event("Restoring desktop notifications after recording.")

        if "xfce4-notifyd" in self.killed_notification_processes:
            code, out, err = self.run_command(["bash", "-lc", "nohup xfce4-notifyd >/dev/null 2>&1 &"])
            self.log_event(
                f"restart xfce4-notifyd return_code={code}; "
                f"stdout={out if out else '[none]'}; "
                f"stderr={err if err else '[none]'}"
            )

        self.notifications_suppressed = False
        self.killed_notification_processes = []
        self.log_event("Desktop notification restore complete.")

    def apply_power_saving_for_recording(self):
        if self.power_saving_active:
            self.log_event("Recording power policy already active.")
            return

        self.log_event("Applying recording power policy.")
        self.log_event("Policy: Bluetooth always OFF. Wi-Fi OFF only during recording. Wi-Fi ON immediately after recording stops. Display remains ON.")

        self.suppress_desktop_notifications()
        self.force_bluetooth_off()
        self.wifi_off_for_recording()

        self.power_saving_active = True
        self.log_event("Recording power policy is now active.")

    def restore_power_after_recording(self):
        self.log_event("Restoring post-recording power/network policy.")

        # Wi-Fi must come back after recording.
        self.wifi_on_after_recording()

        # Bluetooth should remain off permanently.
        self.force_bluetooth_off()

        self.power_saving_active = False
        self.saved_wifi_soft_blocked = None
        self.saved_bluetooth_soft_blocked = None

        self.log_event("Post-recording power/network restore complete.")
        self.restore_desktop_notifications()




    def ensure_recording_banner(self):
        """Create a compact recording banner that does not affect layout."""
        try:
            if hasattr(self, "recording_banner") and self.recording_banner is not None:
                return
        except Exception:
            pass

        self.recording_banner = tk.Frame(
            self.root,
            bg="#00a000",
            bd=4,
            relief="raised",
            highlightthickness=0,
        )

        self.recording_banner_combined = tk.Label(
            self.recording_banner,
            text="RECORDING   00:00:00",
            bg="#00a000",
            fg="white",
            font=("Arial", 30, "bold"),
            anchor="center",
        )
        self.recording_banner_combined.pack(fill="both", expand=True, padx=8, pady=4)

    def show_large_recording_banner(self):
        """Show recording banner in the bottom third without changing layout."""
        try:
            self.ensure_recording_banner()

            screen_w = self.root.winfo_screenwidth()
            screen_h = self.root.winfo_screenheight()

            banner_w = screen_w - 120
            banner_h = 76

            x = 60
            y = int(screen_h * 0.60)

            self.recording_banner.place(x=x, y=y, width=banner_w, height=banner_h)
            self.recording_banner.lift()
        except Exception:
            pass

    def hide_large_recording_banner(self):
        """Hide recording banner."""
        try:
            if hasattr(self, "recording_banner") and self.recording_banner is not None:
                self.recording_banner.place_forget()
        except Exception:
            pass

    def update_large_recording_banner(self):
        """Update compact recording banner timer using a dedicated banner start time."""
        try:
            if not getattr(self, "recording", False):
                self.hide_large_recording_banner()
                return

            if not hasattr(self, "recording_banner_start_time") or self.recording_banner_start_time is None:
                self.recording_banner_start_time = time.time()

            elapsed = int(time.time() - self.recording_banner_start_time)

            h = elapsed // 3600
            m = (elapsed % 3600) // 60
            s = elapsed % 60

            self.show_large_recording_banner()

            if hasattr(self, "recording_banner_combined"):
                self.recording_banner_combined.config(
                    text=f"RECORDING   {h:02d}:{m:02d}:{s:02d}"
                )

            # Self-reschedule so the timer works even if another timer loop is not calling it.
            self.root.after(500, self.update_large_recording_banner)

        except Exception:
            pass


    def ensure_post_recording_eject_button(self):
        """Create a large EJECT button that appears only after recording stops."""
        try:
            if hasattr(self, "post_recording_eject_button") and self.post_recording_eject_button is not None:
                return
        except Exception:
            pass

        self.post_recording_eject_button = tk.Button(
            self.root,
            text="EJECT",
            command=self.post_recording_eject_clicked,
            bg="#ffcc00",
            fg="black",
            activebackground="#e0aa00",
            activeforeground="black",
            font=("Arial", 18, "bold"),
            relief="raised",
            bd=8,
            padx=8,
            pady=6,
        )

    def show_post_recording_eject_button(self):
        """Show large EJECT button in the lower-right dead space after recording finishes."""
        try:
            self.ensure_post_recording_eject_button()

            screen_w = self.root.winfo_screenwidth()
            screen_h = self.root.winfo_screenheight()

            button_w = 210
            button_h = 86

            # Lower-right area, above the bottom edge. Does not affect app layout.
            x = screen_w - button_w - 35
            y = int(screen_h * 0.72)

            self.post_recording_eject_button.config(
                text="EJECT",
                state="normal",
                bg="#ffcc00",
                fg="black",
            )
            self.post_recording_eject_button.place(x=x, y=y, width=button_w, height=button_h)
            self.post_recording_eject_button.lift()
        except Exception:
            pass

    def hide_post_recording_eject_button(self):
        """Hide the post-recording EJECT button."""
        try:
            if hasattr(self, "post_recording_eject_button") and self.post_recording_eject_button is not None:
                self.post_recording_eject_button.place_forget()
        except Exception:
            pass

    def post_recording_eject_clicked(self):
        """Eject USB from the temporary post-recording button, then hide button after successful eject."""
        try:
            if hasattr(self, "post_recording_eject_button") and self.post_recording_eject_button is not None:
                self.post_recording_eject_button.config(
                    text="EJECTING...",
                    state="disabled",
                    bg="#c08000",
                    fg="white",
                )
                self.post_recording_eject_button.lift()
                self.root.update_idletasks()
        except Exception:
            pass

        success = False
        try:
            success = self.eject_drive()
        except Exception as e:
            try:
                self.log_event(f"Post-recording EJECT button error: {e}")
            except Exception:
                pass

        if success:
            self.hide_post_recording_eject_button()
        else:
            self.post_recording_eject_button.config(
                text="EJECT", state="normal", bg="#ffcc00", fg="black"
            )

    def check_post_recording_eject_complete(self):
        """Hide the temporary eject button once the USB is no longer mounted."""
        try:
            drive = self.find_usb_drive()
            if not drive or not drive.get("mountpoint"):
                self.hide_post_recording_eject_button()
            else:
                # Eject did not complete. Leave button visible so user can try again.
                if hasattr(self, "post_recording_eject_button") and self.post_recording_eject_button is not None:
                    self.post_recording_eject_button.config(
                        text="EJECT",
                        state="normal",
                        bg="#ffcc00",
                        fg="black",
                    )
                    self.post_recording_eject_button.lift()
        except Exception:
            # If something fails, do not trap the user. Restore the button.
            try:
                self.post_recording_eject_button.config(
                    text="EJECT",
                    state="normal",
                    bg="#ffcc00",
                    fg="black",
                )
            except Exception:
                pass


    def create_after_recording_eject_button(self):
        """Create the large post-recording EJECT button."""
        if hasattr(self, "after_recording_eject_button") and self.after_recording_eject_button is not None:
            return

        self.after_recording_eject_button = tk.Button(
            self.root,
            text="EJECT",
            command=self.after_recording_eject_clicked,
            bg="#ffcc00",
            fg="black",
            activebackground="#e6b800",
            activeforeground="black",
            font=("Arial", 20, "bold"),
            relief="raised",
            bd=8,
        )

    def show_after_recording_eject_button(self):
        """Show the large post-recording EJECT button."""
        try:
            self.create_after_recording_eject_button()

            screen_w = self.root.winfo_screenwidth()
            screen_h = self.root.winfo_screenheight()

            button_w = 230
            button_h = 88
            x = screen_w - button_w - 35
            y = int(screen_h * 0.66)

            self.after_recording_eject_button.config(
                text="EJECT",
                state="normal",
                bg="#ffcc00",
                fg="black",
            )
            self.after_recording_eject_button.place(x=x, y=y, width=button_w, height=button_h)
            self.after_recording_eject_button.lift()
            self.root.update_idletasks()

            try:
                self.log_event("Post-recording EJECT button shown.")
            except Exception:
                pass

        except Exception as e:
            try:
                self.log_event(f"Could not show post-recording EJECT button: {e}")
            except Exception:
                pass

    def hide_after_recording_eject_button(self):
        """Hide the large post-recording EJECT button."""
        try:
            if hasattr(self, "after_recording_eject_button") and self.after_recording_eject_button is not None:
                self.after_recording_eject_button.place_forget()
        except Exception:
            pass

    def after_recording_eject_clicked(self):
        """Eject USB from the large post-recording EJECT button."""
        try:
            self.after_recording_eject_button.config(
                text="EJECTING...",
                state="disabled",
                bg="#c08000",
                fg="white",
            )
            self.after_recording_eject_button.lift()
            self.root.update_idletasks()
        except Exception:
            pass

        success = False
        try:
            success = self.eject_drive()
        except Exception as e:
            try:
                self.log_event(f"Large post-recording EJECT button failed: {e}")
            except Exception:
                pass

        if success:
            self.hide_after_recording_eject_button()
        else:
            self.after_recording_eject_button.config(
                text="EJECT", state="normal", bg="#ffcc00", fg="black"
            )

    def start_recording(self):
        self.hide_after_recording_eject_button()
        self.hide_post_recording_eject_button()
        self.usb_info = self.find_usb_drive()
        self.mic_ok = self.check_microphone()

        usb_good = self.usb_info is not None and self.usb_info.get("formatted_ok", False)

        if not self.mic_ok or not self.alsa_devices:
            self.record_status_label.config(
                text="Cannot record: microphone not detected correctly",
                fg="#d50000"
            )
            return

        if self.usb_info is None:
            self.record_status_label.config(
                text="Cannot record: USB drive not found",
                fg="#d50000"
            )
            return

        if not usb_good:
            self.record_status_label.config(
                text="Cannot record: USB drive needs formatting",
                fg="#d50000"
            )
            return

        with self.camera_frame_lock:
            camera_ready = (
                self.camera_latest_frame is not None
                and time.monotonic() - self.camera_latest_frame_time <= 3
            )

        mountpoint = Path(self.usb_info["mountpoint"])
        session_start = datetime.now()
        (self.session_folder, self.session_id,
         self.session_log_path, self.video_path) = recording_paths(mountpoint, session_start)
        self.session_folder.mkdir(parents=True, exist_ok=True)
        self.video_error = None
        self.video_thread = None

        # Freeze the displayed names for the entire session. Each microphone
        # gets a dedicated folder and every WAV repeats the same identifier.
        self.session_mic_names = []
        self.mic_session_folders = {}
        for mic_number, mic in enumerate(self.alsa_devices, 1):
            configured_name = (
                self.mic_names[mic_number - 1]
                if mic_number - 1 < len(self.mic_names) else ""
            )
            safe_name = self.sanitize_mic_name(configured_name) or "unnamed"
            self.session_mic_names.append(safe_name)
            mic_folder = self.session_folder / f"mic{mic_number:02d}_{safe_name}"
            mic_folder.mkdir(parents=True, exist_ok=True)
            self.mic_session_folders[mic_number] = mic_folder

        self.chunk_index = 0
        self.record_start_time = session_start
        self.last_recording_seconds = None
        self.session_files = []
        self.recording = True

        self.recording_start_monotonic = time.monotonic()
        self.write_session_log_header()
        self.log_event("Recording session initialized.")
        self.log_event(f"Recording {len(self.alsa_devices)} microphone(s) simultaneously: {self.alsa_devices}")
        self.log_event(f"Session microphone names: {self.session_mic_names}")
        self.log_event(f"Microphone recording folders: {self.mic_session_folders}")
        self.log_event(f"Session folder created: {self.session_folder}")
        if camera_ready:
            self.log_event(f"Camera video output: {self.video_path}")
        else:
            self.log_event("No live camera at session start; recording audio only.")
        self.log_event(f"Chunk length set to {CHUNK_SECONDS} seconds.")
        self.log_event("Recording start requested from UI.")

        self.apply_power_saving_for_recording()

        self.record_status_label.config(
            text="Recording\nElapsed: 0 sec",
            fg="#1b5e20"
        )

        self.update_record_buttons()

        # Show large green recording-time banner during active recording.
        try:
            self.recording_banner_start_time = time.time()
            self.show_large_recording_banner()
            self.update_large_recording_banner()
            self.log_event("Large green recording banner shown.")
        except Exception as e:
            try:
                self.log_event(f"Could not show large recording banner: {e}")
            except Exception:
                pass

        if camera_ready:
            self.video_thread = threading.Thread(
                target=self.video_record_worker,
                daemon=True
            )
            self.video_thread.start()

        self.recording_thread = threading.Thread(
            target=self.record_worker,
            daemon=True
        )
        self.recording_thread.start()

    def stop_recording(self):
        self.recording_banner_start_time = None
        self.hide_large_recording_banner()
        self.hide_large_recording_banner()
        if not self.recording:
            return

        self.recording = False

        # Prompt every active recorder to finalize its WAV immediately. The
        # worker also performs this check, so a race here is harmless.
        for proc in list(self.current_arecord_processes.values()):
            try:
                if proc.poll() is None:
                    os.killpg(os.getpgid(proc.pid), signal.SIGINT)
            except Exception:
                pass

        if self.record_start_time is not None:
            self.last_recording_seconds = int(time.monotonic() - getattr(self, "recording_start_monotonic", time.monotonic()))
        else:
            self.last_recording_seconds = 0

        elapsed_text = self.format_seconds(self.last_recording_seconds)

        self.log_event("STOP pressed by user.")
        self.log_event("Stop requested. The recording worker will finalize and keep the current partial WAV segment.")
        self.log_event(f"Elapsed time at stop request: {elapsed_text}.")

        self.record_status_label.config(
            text=f"Stopping...\nFinalizing WAV file\nElapsed: {elapsed_text}",
            fg="#b26a00"
        )

        self.update_record_buttons()

    def record_worker(self):
        self.log_event("Recording worker thread started.")
        self.log_event("Recording mode: app-controlled WAV chunks.")
        self.log_event(f"Each full segment is {CHUNK_SECONDS} seconds. A STOP press finalizes the current shorter segment.")

        while self.recording:
            recordings = []
            for mic_number, mic in enumerate(self.alsa_devices, 1):
                safe_name = self.session_mic_names[mic_number - 1]
                filename = (
                    f"{self.session_id}_mic{mic_number:02d}_{safe_name}_"
                    f"{self.chunk_index:04d}.wav"
                )
                output_path = self.mic_session_folders[mic_number] / filename
                cmd = [
                    "arecord", "-D", mic["alsa_device"],
                    "-f", "S16_LE", "-r", str(TARGET_SAMPLE_RATE),
                    "-c", str(CHANNELS), str(output_path)
                ]
                recordings.append((mic_number, mic, output_path, cmd))

            self.log_event("")
            self.log_event(f"Starting chunk {self.chunk_index}.")
            for mic_number, mic, output_path, cmd in recordings:
                self.log_event(f"Microphone {mic_number} output WAV file: {output_path}")
                self.log_event(f"Microphone {mic_number} arecord command: {self.command_text(cmd)}")
            self.log_event(f"Planned maximum chunk duration: {CHUNK_SECONDS} seconds.")
            self.log_event(f"Expected full 5-minute chunk size estimate: {BYTES_PER_SECOND * CHUNK_SECONDS} bytes plus WAV header.")

            chunk_start = datetime.now()
            chunk_start_monotonic = time.monotonic()
            chunk_start_monotonic = time.monotonic()
            processes = {}
            stop_reason = "unknown"

            try:
                for mic_number, mic, output_path, cmd in recordings:
                    proc = subprocess.Popen(
                        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        text=True, preexec_fn=os.setsid
                    )
                    processes[mic_number] = (proc, mic, output_path, cmd)
                    self.log_event(f"Microphone {mic_number} arecord PID: {proc.pid}")

                self.current_arecord_processes = {
                    mic_number: item[0] for mic_number, item in processes.items()
                }
                self.current_arecord_process = next(
                    iter(self.current_arecord_processes.values()), None
                )

                while True:
                    exited = [
                        (mic_number, item[0].returncode)
                        for mic_number, item in processes.items()
                        if item[0].poll() is not None
                    ]
                    if exited:
                        stop_reason = f"microphone process exited early: {exited}"
                        self.recording = False
                        break

                    elapsed = time.monotonic() - chunk_start_monotonic

                    if not self.recording:
                        stop_reason = "user pressed STOP"
                        break

                    if elapsed >= CHUNK_SECONDS:
                        stop_reason = "5-minute chunk duration reached"
                        break

                    time.sleep(0.1)

                self.log_event(f"Stopping all microphone processes. Reason: {stop_reason}.")
                for proc, mic, output_path, cmd in processes.values():
                    if proc.poll() is None:
                        os.killpg(os.getpgid(proc.pid), signal.SIGINT)

                for mic_number, (proc, mic, output_path, cmd) in processes.items():
                    try:
                        stdout, stderr = proc.communicate(timeout=20)
                    except subprocess.TimeoutExpired:
                        self.log_event(f"Microphone {mic_number} did not exit after SIGINT; sending SIGTERM.")
                        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                        try:
                            stdout, stderr = proc.communicate(timeout=10)
                        except subprocess.TimeoutExpired:
                            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                            stdout, stderr = proc.communicate(timeout=5)

                    self.log_event(f"Microphone {mic_number} return code: {proc.returncode}")
                    self.log_event(f"Microphone {mic_number} stdout: {stdout.strip() if stdout and stdout.strip() else '[none]'}")
                    self.log_event(f"Microphone {mic_number} stderr: {stderr.strip() if stderr and stderr.strip() else '[none]'}")

                    if output_path.exists():
                        size_bytes = output_path.stat().st_size
                        self.session_files.append(str(output_path))
                        self.log_event(f"WAV file kept: {output_path} ({size_bytes} bytes)")
                        if size_bytes < 1000:
                            self.log_event(f"WARNING: Microphone {mic_number} WAV file is very small.")
                    else:
                        self.log_event(f"ERROR: Microphone {mic_number} WAV file missing: {output_path}")
                        self.recording = False

                chunk_end = datetime.now()
                chunk_elapsed = int((chunk_end - chunk_start).total_seconds())

                self.log_event(f"Chunk {self.chunk_index} ended.")
                self.log_event(f"Chunk stop reason: {stop_reason}.")
                self.log_event(f"Chunk elapsed time: {self.format_seconds(chunk_elapsed)}.")
                if not self.recording and stop_reason.startswith("microphone process exited early"):
                    self.root.after(0, lambda: self.record_status_label.config(
                        text="Recording stopped\nA microphone disconnected or failed",
                        fg="#d50000"
                    ))

            except Exception as e:
                self.recording = False
                self.log_event(f"Recording error in worker thread: {e}")
                for proc, mic, output_path, cmd in processes.values():
                    try:
                        if proc.poll() is None:
                            os.killpg(os.getpgid(proc.pid), signal.SIGINT)
                    except Exception:
                        pass
                self.root.after(
                    0,
                    lambda err=e: self.record_status_label.config(
                        text=f"Recording error: {err}",
                        fg="#d50000"
                    )
                )
                break

            finally:
                self.current_arecord_process = None
                self.current_arecord_processes = {}

            self.chunk_index += 1

            # If STOP was pressed during this chunk, do not start another chunk.
            if not self.recording:
                break

        if self.record_start_time is not None:
            final_seconds = int(time.monotonic() - getattr(self, "recording_start_monotonic", time.monotonic()))
        else:
            final_seconds = self.last_recording_seconds or 0

        if self.video_thread is not None:
            # Never offer Eject while the MP4 is still being finalized.
            self.video_thread.join()

        self.last_recording_seconds = final_seconds
        elapsed_text = self.format_seconds(final_seconds)

        self.log_event("Recording worker thread finished.")
        self.root.after(500, self.show_after_recording_eject_button)
        self.log_event(f"Final session elapsed time: {elapsed_text}.")
        self.log_event(f"Final file list: {self.session_files}")

        def finish_ui():
            self.restore_power_after_recording()
            if self.video_error:
                self.record_status_label.config(
                    text=f"Recording stopped\nLength: {elapsed_text}\nCamera video failed; check session log.\nPress Eject when ready.",
                    fg="#b26a00"
                )
            else:
                self.record_status_label.config(
                    text=f"Recording stopped\nLength: {elapsed_text}\nWireless restored\nPress Eject when ready.",
                    fg="black"
                )
            self.update_record_buttons()

        self.root.after(0, finish_ui)

    def close_app(self):
        self.camera_stop_event.set()
        if self.camera_process is not None and self.camera_process.poll() is None:
            self.camera_process.terminate()
            try:
                self.camera_process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.camera_process.kill()
                try:
                    self.camera_process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    pass
        if self.recording:
            self.log_event("Close App pressed while recording. Stopping recording before closing.")
            self.stop_recording()

        self.restore_power_after_recording()
        self.restore_desktop_notifications()
        self.root.destroy()

    def format_seconds(self, seconds):
        if seconds is None:
            seconds = 0

        seconds = max(0, int(seconds))

        days = seconds // 86400
        seconds %= 86400
        hours = seconds // 3600
        seconds %= 3600
        minutes = seconds // 60
        seconds %= 60

        if days > 0:
            return f"{days} d {hours} h {minutes} min"
        if hours > 0:
            return f"{hours} h {minutes} min"
        if minutes > 0:
            return f"{minutes} min {seconds} sec"
        return f"{seconds} sec"


def main():
    root = tk.Tk()
    app = USVStatusApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
