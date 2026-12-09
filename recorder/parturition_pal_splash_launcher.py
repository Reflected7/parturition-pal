#!/usr/bin/env python3

import tkinter as tk
from pathlib import Path
from PIL import Image, ImageTk

SPLASH = Path(__file__).with_name("parturition_pal.png")
if not SPLASH.is_file():
    SPLASH = Path(__file__).with_name("parturition_pal_mouse_icon.png")

root = tk.Tk()
root.configure(bg="black")
root.overrideredirect(True)
root.attributes("-fullscreen", True)
root.update_idletasks()

screen_w = root.winfo_screenwidth()
screen_h = root.winfo_screenheight()
root.geometry(f"{screen_w}x{screen_h}+0+0")

img = Image.open(SPLASH).convert("RGBA")
img_w, img_h = img.size

scale = min(screen_w / img_w, screen_h / img_h)
new_w = max(1, int(img_w * scale))
new_h = max(1, int(img_h * scale))

img = img.resize((new_w, new_h), Image.LANCZOS)
tk_img = ImageTk.PhotoImage(img)

canvas = tk.Canvas(root, width=screen_w, height=screen_h, bg="black", bd=0, highlightthickness=0)
canvas.pack(fill="both", expand=True)
canvas.create_image(screen_w // 2, screen_h // 2, image=tk_img, anchor="center")
canvas.image = tk_img

root.after(1500, root.destroy)
root.bind("<Escape>", lambda e: root.destroy())
root.bind("<Button-1>", lambda e: root.destroy())
root.mainloop()
