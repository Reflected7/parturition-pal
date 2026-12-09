#!/usr/bin/env python3

import os
import glob
import queue
import subprocess
import threading
import time
import tkinter as tk
from pathlib import Path

try:
    from PIL import Image, ImageTk, ImageDraw
except Exception:
    Image = None
    ImageTk = None
    ImageDraw = None

APPDIR = Path(__file__).resolve().parent
STATE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "parturition-pal"
STATE.mkdir(parents=True, exist_ok=True)
APP_ICON = APPDIR / "parturition_pal_mouse_icon.png"
USB_ICON = APPDIR / "usb_drive_icon.png"
TEST_ICON = APPDIR / "microphone_test_icon.png"
CAMERA_ICON = APPDIR / "thermal_camera_icon.png"

APP_LAUNCH = str(APPDIR / "start_parturition_pal.sh")
USB_LAUNCH = str(APPDIR / "open_usv_drive.sh")
TEST_LAUNCH = str(APPDIR / "start_mic_test.sh")
CAMERA_LAUNCH = "camera"
LOG = STATE / "kiosk_launch.log"

exit_clicks = []
launch_in_progress = False
camera_page = None
camera_process = None
camera_stop = None
camera_frames = None

CAMERA_WIDTH = 160
CAMERA_HEIGHT = 120
CAMERA_FRAME_BYTES = CAMERA_WIDTH * CAMERA_HEIGHT * 3


def log(msg):
    try:
        with open(LOG, "a") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}\n")
    except Exception:
        pass


def make_usb_icon(path):
    if path.exists() or Image is None or ImageDraw is None:
        return

    img = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((96, 150, 416, 380), radius=35, fill=(245, 245, 245, 255))
    d.rounded_rectangle((125, 180, 387, 350), radius=20, fill=(60, 60, 60, 255))
    d.rectangle((190, 80, 322, 150), fill=(210, 210, 210, 255))
    d.rectangle((215, 100, 245, 125), fill=(35, 35, 35, 255))
    d.rectangle((267, 100, 297, 125), fill=(35, 35, 35, 255))
    d.rounded_rectangle((145, 395, 367, 430), radius=12, fill=(245, 245, 245, 255))
    img.save(path)


def make_test_icon(path):
    if path.exists() or Image is None or ImageDraw is None:
        return
    img = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((200, 70, 312, 292), radius=56, fill=(245, 245, 245, 255))
    d.arc((150, 135, 362, 365), 0, 180, fill=(245, 245, 245, 255), width=28)
    d.line((256, 350, 256, 420), fill=(245, 245, 245, 255), width=28)
    d.line((185, 420, 327, 420), fill=(245, 245, 245, 255), width=28)
    img.save(path)


def make_camera_icon(path):
    if path.exists() or Image is None or ImageDraw is None:
        return
    img = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    white = (245, 245, 245, 255)
    d.rounded_rectangle((58, 150, 454, 388), radius=38, fill=white)
    d.rounded_rectangle((112, 113, 238, 162), radius=13, fill=white)
    d.ellipse((166, 168, 346, 348), fill=(35, 35, 35, 255))
    d.ellipse((199, 201, 313, 315), outline=white, width=17)
    d.rounded_rectangle((380, 181, 427, 208), radius=8, fill=(35, 35, 35, 255))
    img.save(path)


def load_icon(path, size):
    if Image is None or ImageTk is None or not Path(path).exists():
        return None

    img = Image.open(path).convert("RGBA")
    img.thumbnail((size, size), Image.LANCZOS)

    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    x = (size - img.width) // 2
    y = (size - img.height) // 2
    canvas.paste(img, (x, y), img)

    return ImageTk.PhotoImage(canvas)


def launch_and_exit(script_path):
    global launch_in_progress
    if launch_in_progress:
        return
    launch_in_progress = True
    log(f"Button pressed. Launching {script_path}")

    env = os.environ.copy()
    env["DISPLAY"] = env.get("DISPLAY", ":0")
    env["XAUTHORITY"] = env.get("XAUTHORITY", str(Path.home() / ".Xauthority"))
    env["XDG_RUNTIME_DIR"] = env.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    env["WAYLAND_DISPLAY"] = env.get("WAYLAND_DISPLAY", "wayland-0")

    # App launch: replace the kiosk process with the app startup script.
    # This prevents the kiosk from disappearing before the app takes over.
    if script_path in (APP_LAUNCH, TEST_LAUNCH):
        try:
            log(f"Replacing kiosk process with launcher: {script_path}")
            root.attributes("-topmost", False)
            root.withdraw()
            root.update_idletasks()
        except Exception:
            pass

        os.environ.update(env)
        os.execl(script_path, script_path)

    # USB launch: open the drive, wait briefly, then close kiosk.
    try:
        proc = subprocess.Popen(
            [script_path],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            start_new_session=True,
            close_fds=True,
        )
        log(f"Submitted USB launch script PID={proc.pid}")

        # Give pcmanfm time to open before removing kiosk.
        root.after(800, lambda: root.attributes("-topmost", False))
        root.after(900, root.destroy)

    except Exception as e:
        launch_in_progress = False
        log(f"FAILED to launch {script_path}: {e}")
        # Do not close kiosk if launch failed.
        try:
            root.attributes("-topmost", True)
            root.deiconify()
            root.lift()
        except Exception:
            pass


def camera_device():
    matches = sorted(glob.glob("/dev/v4l/by-id/usb-GroupGets_PureThermal*video-index0"))
    return matches[0] if matches else None


def read_camera_frames(proc, stop_event, frames):
    while not stop_event.is_set():
        frame = proc.stdout.read(CAMERA_FRAME_BYTES)
        if len(frame) != CAMERA_FRAME_BYTES:
            break
        try:
            frames.put_nowait(frame)
        except queue.Full:
            try:
                frames.get_nowait()
            except queue.Empty:
                pass
            frames.put_nowait(frame)


def close_camera():
    global camera_page, camera_process, camera_stop, camera_frames
    if camera_stop is not None:
        camera_stop.set()
    if camera_process is not None:
        camera_process.terminate()
        try:
            camera_process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            camera_process.kill()
            camera_process.wait()
        camera_process = None
    if camera_page is not None:
        camera_page.destroy()
        camera_page = None
    camera_stop = None
    camera_frames = None
    camera_tile.circle_canvas.itemconfig(camera_tile.circle_id, outline="white", width=5)


def show_camera():
    global camera_page, camera_process, camera_stop, camera_frames
    if camera_page is not None:
        return

    camera_page = tk.Frame(root, bg="black")
    page = camera_page
    page.place(x=0, y=0, relwidth=1, relheight=1)
    page.lift()

    header = tk.Frame(page, bg="black")
    header.pack(fill="x", padx=24, pady=(18, 8))
    tk.Button(
        header, text="← Back", command=close_camera, font=("Arial", 18, "bold"),
        fg="white", bg="black", activeforeground="white", activebackground="#333333",
        bd=0, highlightthickness=0, cursor="hand2",
    ).pack(side="left")
    tk.Label(header, text="Thermal Camera", font=("Arial", 22, "bold"),
             fg="white", bg="black").pack(side="left", expand=True)

    display = tk.Label(page, text="Connecting to camera…", font=("Arial", 20),
                       fg="white", bg="black")
    display.pack(expand=True)
    status = tk.Label(page, text="Live thermal view", font=("Arial", 15),
                      fg="white", bg="black")
    status.pack(pady=(8, 24))

    device = camera_device()
    if device is None:
        display.config(text="Thermal camera is not connected")
        status.config(text="Check the camera's USB connection")
        return

    camera_stop = threading.Event()
    camera_frames = queue.Queue(maxsize=1)
    try:
        camera_process = subprocess.Popen(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "v4l2",
             "-input_format", "uyvy422", "-video_size", "160x120", "-framerate", "9",
             "-i", device, "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            bufsize=CAMERA_FRAME_BYTES * 2,
        )
    except OSError as exc:
        log(f"Camera launch failed: {exc}")
        display.config(text="Unable to open thermal camera")
        status.config(text="Check the camera connection")
        return

    threading.Thread(target=read_camera_frames,
                     args=(camera_process, camera_stop, camera_frames), daemon=True).start()
    frame_seen = [False]

    def update_frame():
        if camera_page is not page or not page.winfo_exists():
            return
        try:
            frame = camera_frames.get_nowait()
        except queue.Empty:
            if camera_process is None:
                return
            if camera_process.poll() is not None:
                display.config(text="Camera feed stopped", image="")
                status.config(text="Check the camera connection, then return and reopen")
            else:
                root.after(60, update_frame)
            return

        frame_seen[0] = True
        width = min(screen_w - 80, int((screen_h - 165) * 4 / 3))
        width = max(CAMERA_WIDTH, width)
        height = width * 3 // 4
        image = Image.frombytes("RGB", (CAMERA_WIDTH, CAMERA_HEIGHT), frame)
        image = image.resize((width, height), Image.BILINEAR)
        photo = ImageTk.PhotoImage(image)
        display.config(image=photo, text="")
        display.image_ref = photo
        root.after(60, update_frame)

    def check_first_frame():
        global camera_process
        if camera_page is not page or frame_seen[0] or camera_process is None:
            return
        log("Camera connected but no video frames arrived within five seconds")
        camera_stop.set()
        camera_process.terminate()
        try:
            camera_process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            camera_process.kill()
            camera_process.wait()
        camera_process = None
        display.config(text="Camera connected, but no video frames", image="")
        status.config(text="Check the thermal sensor and USB connection, then reopen Camera")

    root.after(60, update_frame)
    root.after(5000, check_first_frame)

def make_circle_tile(parent, text, icon_path, script_path, tile_size, icon_size):
    frame = tk.Frame(parent, bg="black", width=tile_size, height=tile_size + 52, bd=0, highlightthickness=0)
    frame.grid_propagate(False)
    frame.pack_propagate(False)

    canvas = tk.Canvas(
        frame,
        width=tile_size,
        height=tile_size,
        bg="black",
        bd=0,
        highlightthickness=0,
        relief="flat",
    )
    canvas.pack()

    margin = 8
    outline_width = 5
    circle = canvas.create_oval(
        margin,
        margin,
        tile_size - margin,
        tile_size - margin,
        outline="white",
        width=outline_width,
        fill="black",
    )

    icon = load_icon(icon_path, icon_size)

    if icon:
        canvas_icon = canvas.create_image(tile_size // 2, tile_size // 2, image=icon, anchor="center")
        canvas.icon_ref = icon
    else:
        canvas_icon = canvas.create_text(
            tile_size // 2,
            tile_size // 2,
            text="■",
            font=("Arial", int(icon_size * 0.55), "bold"),
            fill="white",
        )

    label = tk.Label(
        frame,
        text=text,
        font=("Arial", 14, "bold"),
        fg="white",
        bg="black",
        bd=0,
        highlightthickness=0,
        wraplength=tile_size + 20,
        justify="center",
        anchor="center",
    )
    label.pack(fill="x", pady=(4, 0))

    def touched(event=None):
        if launch_in_progress:
            return "break"
        log(f"Touched tile: {text}")
        canvas.itemconfig(circle, outline="red", width=8)
        root.update_idletasks()
        if script_path == CAMERA_LAUNCH:
            root.after(120, show_camera)
        else:
            root.after(120, lambda: launch_and_exit(script_path))
        return "break"

    for target in (frame, canvas, label):
        target.bind("<Button-1>", touched)

    canvas.tag_bind(circle, "<Button-1>", touched)
    canvas.tag_bind(canvas_icon, "<Button-1>", touched)

    frame.circle_canvas = canvas
    frame.circle_id = circle
    return frame


def secret_exit(event=None):
    now = time.time()
    exit_clicks.append(now)

    while exit_clicks and now - exit_clicks[0] > 5:
        exit_clicks.pop(0)

    if len(exit_clicks) >= 5:
        log("Secret desktop exit triggered.")
        root.attributes("-topmost", False)
        root.destroy()


make_usb_icon(USB_ICON)
make_test_icon(TEST_ICON)
make_camera_icon(CAMERA_ICON)

root = tk.Tk()
root.title("Parturition Pal Kiosk")
root.configure(bg="black")
root.overrideredirect(True)
root.attributes("-fullscreen", True)
root.attributes("-topmost", True)

root.update_idletasks()
screen_w = root.winfo_screenwidth()
screen_h = root.winfo_screenheight()
root.geometry(f"{screen_w}x{screen_h}+0+0")

main = tk.Frame(root, bg="black")
main.pack(fill="both", expand=True)

# Fixed kiosk sizing for small Pi touchscreen.
# Avoid percentage scaling because touchscreen-reported resolution can make icons huge.
tile_size = 150
icon_size = 82

row = tk.Frame(main, bg="black")
row.place(relx=0.5, rely=0.5, anchor="center")

app_tile = make_circle_tile(row, "Part Pal", APP_ICON, APP_LAUNCH, tile_size, icon_size)
usb_tile = make_circle_tile(row, "USB", USB_ICON, USB_LAUNCH, tile_size, icon_size)
test_tile = make_circle_tile(row, "Mic\nTest", TEST_ICON, TEST_LAUNCH, tile_size, icon_size)
camera_tile = make_circle_tile(row, "Camera\nTest", CAMERA_ICON, CAMERA_LAUNCH, tile_size, icon_size)

app_tile.grid(row=0, column=0, padx=12, pady=0)
usb_tile.grid(row=0, column=1, padx=12, pady=0)
test_tile.grid(row=0, column=2, padx=12, pady=0)
camera_tile.grid(row=0, column=3, padx=12, pady=0)

HOTSPOT_SIZE = 60
hotspot = tk.Frame(root, bg="black", width=HOTSPOT_SIZE, height=HOTSPOT_SIZE, bd=0, highlightthickness=0)
hotspot.place(x=screen_w - HOTSPOT_SIZE, y=screen_h - HOTSPOT_SIZE)
hotspot.bind("<Button-1>", secret_exit)

root.bind("<Control-Alt-d>", lambda e: root.destroy())

def keep_front():
    try:
        root.attributes("-topmost", True)
        root.lift()
        root.focus_force()
    except Exception:
        pass
    root.after(2000, keep_front)

log("Kiosk started.")
keep_front()
root.mainloop()
log("Kiosk exited.")
