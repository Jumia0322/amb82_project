import serial

PORT = "COM8"  # 改成 AMB82-Mini 的實際 COM Port
BAUD = 115200

# 只顯示這些開頭的行，其餘 SDK 雜訊全部丟棄
SHOW_PREFIXES = ("[CMD]", "!CMD:", "score=")

with serial.Serial(PORT, BAUD, timeout=0.1) as ser:
    print(f"已連線 {PORT}，開始過濾雜訊（按 Ctrl+C 結束）...")
    while True:
        raw = ser.readline()
        if not raw:
            continue
        line = raw.decode("utf-8", errors="ignore").strip()
        if line.startswith(SHOW_PREFIXES):
            print(line)