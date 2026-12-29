import time
import tkinter as tk
import serial

PORT = "COM8"
BAUD = 115200

GESTURE_MAP = {
    "L": ("⬅️ 左移 (LEFT)", "#1e88e5"),
    "R": ("➡️ 右移 (RIGHT)", "#00897b"),
    "T": ("🔄 翻掌旋轉 (ROTATE)", "#8e24aa"),
    "H": ("👍 比讚保留 (HOLD)", "#43a047"),
    "D": ("⬇️ 下壓快降 (HARD DROP)", "#e53935"),
}

try:
    ser = serial.Serial(PORT, BAUD, timeout=0)
except serial.SerialException as e:
    print(f"無法開啟 {PORT}：{e}")
    print("請確認 Arduino IDE 已完全關閉，且沒有其他程式佔用 COM8。")
    raise SystemExit(1)

root = tk.Tk()
root.title("AMB82-Mini 手勢即時檢驗器")
root.geometry("560x380")
root.configure(bg="#1e1e1e")

main_label = tk.Label(
    root, text="等待手勢...", font=("Microsoft JhengHei", 28, "bold"),
    fg="white", bg="#333333", width=22, height=3
)
main_label.pack(pady=18, padx=20, fill="x")

history_box = tk.Label(
    root, text="最近紀錄：\n（尚未觸發任何手勢）",
    font=("Consolas", 12), fg="#e0e0e0", bg="#262626",
    justify="left", anchor="nw", padx=12, pady=10, height=7
)
history_box.pack(padx=20, fill="x")

status_label = tk.Label(
    root, text="即時數值：等待偵測手部...",
    font=("Consolas", 11), fg="#ffd54f", bg="#1e1e1e"
)
status_label.pack(pady=12)

buf = ""
history = []
cmd_count = 0

def poll_serial():
    global buf, cmd_count
    if ser.in_waiting > 0:
        buf += ser.read(ser.in_waiting).decode("utf-8", errors="ignore")
        while "\n" in buf:
            line, buf = buf.split("\n", 1)
            line = line.strip()
            if not line:
                continue

            cmd = None
            if "!CMD:" in line:
                part = line.split("!CMD:", 1)[1].strip()
                if part:
                    cmd = part[0]
            elif "[CMD]" in line:
                part = line.split("[CMD]", 1)[1].strip()
                if part:
                    cmd = part[0]

            if cmd in GESTURE_MAP:
                cmd_count += 1
                text, color = GESTURE_MAP[cmd]
                ts = time.strftime("%H:%M:%S")
                main_label.config(text=text, bg=color)
                history.insert(0, f"[{ts}] #{cmd_count:02d}  {text}")
                del history[6:]
                history_box.config(text="最近紀錄：\n" + "\n".join(history))
            elif line.startswith("score="):
                status_label.config(text=f"即時數值：{line}")

    root.after(20, poll_serial)

def on_close():
    if ser.is_open:
        ser.close()
    root.destroy()

root.protocol("WM_DELETE_WINDOW", on_close)
root.after(20, poll_serial)
root.mainloop()