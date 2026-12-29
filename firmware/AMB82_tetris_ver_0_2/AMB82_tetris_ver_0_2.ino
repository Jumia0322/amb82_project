#include <math.h>
#include "StreamIO.h"
#include "VideoStream.h"
#include "NNGestureDetection.h"

// ================= 實測校準開關 =================
// 1 = 除錯模式（輸出 [CMD] 與即時數值，tetris.py 也能直接讀）
// 0 = 遊戲模式（只輸出 !CMD:L/R/T/D/H）
#define DEBUG_MODE 1

// 1 = 畫面左右鏡像反轉（若左移變右移改成 0）
#define MIRROR_X 1

// +1 = 往右歪觸發旋轉（右手預設）；若實測往右歪時畫面底部 ang= 顯示負數，改成 -1
#define ROTATE_DIR 1
#define ROTATE_TRIG_DEG 28.0f   // 往右歪超過此角度即觸發旋轉（原本 38° 過嚴）
#define ROTATE_RESET_DEG 12.0f  // 手掌回正到此角度以內才解鎖下一次旋轉

#define COORD_MAX_X 1.0f
#define ENABLE_DUMMY_OSD 1
// ================================================

#if ENABLE_DUMMY_OSD
#include "VideoStreamOverlay.h"
#define CHANNEL 0
VideoSetting config(VIDEO_FHD, 30, VIDEO_H264, 0);
#endif

#define CHANNELNN 3
#define NNWIDTH 192
#define NNHEIGHT 192

VideoSetting configNN(NNWIDTH, NNHEIGHT, 4, VIDEO_RGB, 0);
NNGestureDetection gesturedetect;
StreamIO videoStreamerRGBGD(1, 1);

// 狀態鎖定與冷卻時間變數
bool dropLocked = false;
bool holdLocked = false;
bool rotateLocked = false;

float lastMoveX = -1.0f;  // 記錄上一次移動時的手掌 X 位置（-1 代表尚未初始化）

unsigned long lastMoveTime = 0;
unsigned long lastRotateTime = 0;
unsigned long lastDropTime = 0;
unsigned long lastHoldTime = 0;
unsigned long lastHandSeen = 0;

static inline float dist2(float x1, float y1, float x2, float y2) {
  float dx = x1 - x2;
  float dy = y1 - y2;
  return dx * dx + dy * dy;
}

void sendCmd(char cmd, const char* label) {
#if DEBUG_MODE
  Serial.print("[CMD] ");
  Serial.print(cmd);
  Serial.print(" (");
  Serial.print(label);
  Serial.println(")");
#else
  Serial.print("!CMD:");
  Serial.println(cmd);
#endif
}

void resetStates() {
  dropLocked = false;
  holdLocked = false;
  rotateLocked = false;
  lastMoveX    = -1.0f;
}

void GDPostProcess(std::vector<GestureDetectionResult> results) {
  unsigned long now = millis();

  if (results.empty()) {
    if (now - lastHandSeen > 1500) {
      resetStates();
    }
    return;
  }

  int bestIdx = 0;
  for (size_t i = 1; i < results.size(); i++) {
    if (results[i].score() > results[bestIdx].score()) {
      bestIdx = i;
    }
  }
  GestureDetectionResult& h = results[bestIdx];
  if (h.score() < 55) return;
  lastHandSeen = now;

  // 取出所需關節點
  float x0 = h.xFeature(0), y0 = h.yFeature(0);      // 手腕
  float x6 = h.xFeature(6), y6 = h.yFeature(6);      // 食指中節
  float x8 = h.xFeature(8), y8 = h.yFeature(8);      // 食指尖
  float x9 = h.xFeature(9), y9 = h.yFeature(9);      // 中指根部
  float x10 = h.xFeature(10), y10 = h.yFeature(10);  // 中指中節
  float x12 = h.xFeature(12), y12 = h.yFeature(12);  // 中指尖
  float x14 = h.xFeature(14), y14 = h.yFeature(14);  // 無名指中節
  float x16 = h.xFeature(16), y16 = h.yFeature(16);  // 無名指尖
  float x18 = h.xFeature(18), y18 = h.yFeature(18);  // 小指中節
  float x20 = h.xFeature(20), y20 = h.yFeature(20);  // 小指尖

  float hs2 = dist2(x0, y0, x9, y9);
  float handSize = sqrtf(hs2);
  if (handSize < 1e-4f) return;

  // 嚴格「伸直」判定（指尖比中節更遠，且距離大於手掌基準倍數）
  float d8 = dist2(x0, y0, x8, y8), d6 = dist2(x0, y0, x6, y6);
  float d12 = dist2(x0, y0, x12, y12), d10 = dist2(x0, y0, x10, y10);
  float d16 = dist2(x0, y0, x16, y16), d14 = dist2(x0, y0, x14, y14);
  float d20 = dist2(x0, y0, x20, y20), d18 = dist2(x0, y0, x18, y18);

  bool extIndex = (d8 > d6 * 1.15f) && (d8 > 1.90f * hs2);
  bool extMiddle = (d12 > d10 * 1.15f) && (d12 > 2.00f * hs2);
  bool extRing = (d16 > d14 * 1.15f) && (d16 > 1.80f * hs2);
  bool extPinky = (d20 > d18 * 1.15f) && (d20 > 1.50f * hs2);
  int extCount = extIndex + extMiddle + extRing + extPinky;

  // 嚴格「收攏」判定（與伸直之間留有緩衝死區，消除半彎指模糊地帶）
  bool curlIndex = (d8 < d6 * 1.08f) || (d8 < 1.50f * hs2);
  bool curlMiddle = (d12 < d10 * 1.08f) || (d12 < 1.50f * hs2);
  bool curlRing = (d16 < d14 * 1.08f) || (d16 < 1.45f * hs2);
  bool curlPinky = (d20 < d18 * 1.08f) || (d20 < 1.25f * hs2);
  int curlCount = curlIndex + curlMiddle + curlRing + curlPinky;

  // 手掌平面傾斜角（0° = 直立朝上，+ = 往右歪，- = 往左歪）
  float vx = x9 - x0;
#if MIRROR_X
  vx = -vx;
#endif
  float vy = y0 - y9;
  float angleDeg = atan2f(vx, vy) * 57.29578f;

#if DEBUG_MODE
  static unsigned long lastDbg = 0;
  if (now - lastDbg > 250) {
    lastDbg = now;
    Serial.print("score=");
    Serial.print(h.score());
    Serial.print(" x9=");
    Serial.print(x9, 2);
    Serial.print(" ext=");
    Serial.print(extCount);
    Serial.print(" curl=");
    Serial.print(curlCount);
    Serial.print(" ang=");
    Serial.println(angleDeg, 0);
  }
#endif

  // ---------------- 1. 比耶 ✌️ -> 保留 (Hold: 'H') ----------------
  // 直接比較指尖(8,12,16,20)與中節(6,10,14,18)的上下位置：
    // 食指與中指指尖高於中節、無名指與小指指尖低於(或接近)中節
    bool peaceUp   = (y8  < y6  - 0.08f * handSize) &&
                     (y12 < y10 - 0.08f * handSize);
    bool peaceDown = (y16 > y14 - 0.05f * handSize) &&
                     (y20 > y18 - 0.05f * handSize);
    bool isPeace   = peaceUp && peaceDown;

    if (isPeace) {
        if (!holdLocked && (now - lastHoldTime >= 800)) {
            sendCmd('H', "HOLD");
            holdLocked   = true;
            lastHoldTime = now;
            lastMoveTime = now;
        }
        return;
    } else {
        holdLocked = false;
    }

  // ---------------- 2. 握拳 ✊ -> 快速下降 (Hard Drop: 'D') ----------------
  // 需在畫面安全區內且四指全收攏；觸發後必須重新張開手掌才解鎖
  bool inSafeFrame = (x9 > 0.08f && x9 < 0.92f && y9 > 0.10f && y9 < 0.90f && handSize > 0.07f);
  bool isFist = inSafeFrame && (curlCount == 4) && (extCount == 0);
  if (isFist) {
    if (!dropLocked && (now - lastDropTime >= 900)) {
      sendCmd('D', "HARD_DROP");
      dropLocked = true;
      lastDropTime = now;
      lastMoveTime = now;
    }
    lastMoveX = -1.0f;
    return;
  } else if (extCount >= 3) {
    dropLocked = false;
  }

  // ---------------- 3. 歪掌轉舵 -> 旋轉 (Rotate: 'T') ----------------
  // 張開手掌往左或往右歪斜 >= 38° 觸發一次；回正到 <= 20° 才解鎖下一次
  float rotAng = angleDeg * ROTATE_DIR;
  if (extCount >= 3) {
    if (rotAng >= ROTATE_TRIG_DEG) {
      if (!rotateLocked && (now - lastRotateTime >= 400)) {
        sendCmd('T', "ROTATE");
        rotateLocked = true;
        lastRotateTime = now;
        lastMoveTime = now;
      }
      lastMoveX = -1.0f;
      return;
    } else if (rotAng <= ROTATE_RESET_DEG) {
      rotateLocked = false;
    }
  }

  // ---------------- 4. 直立張掌左右移 -> ('L' / 'R') ----------------
  // 中央 0.30 ~ 0.70 為靜止區；移入左/右區每 420ms 穩定走 1 格，縮回中央即停不反彈
    if (extCount >= 3 && !rotateLocked &&
        rotAng <= (ROTATE_TRIG_DEG - 8.0f) && rotAng >= -40.0f &&
        (now - lastMoveTime >= 420) &&
        (now - lastRotateTime >= 350)) {
        float nx = x9 / COORD_MAX_X;
#if MIRROR_X
        nx = 1.0f - nx;
#endif
        if (nx < 0.30f) {
            sendCmd('L', "LEFT");
            lastMoveTime = now;
        } else if (nx > 0.70f) {
            sendCmd('R', "RIGHT");
            lastMoveTime = now;
        }
    }
}

void setup() {
  Serial.begin(115200);

#if ENABLE_DUMMY_OSD
  Camera.configVideoChannel(CHANNEL, config);
#endif
  Camera.configVideoChannel(CHANNELNN, configNN);
  Camera.videoInit();

  gesturedetect.configVideo(configNN);
  gesturedetect.configThreshold(0.5, 0.3);
  gesturedetect.setResultCallback(GDPostProcess);
  gesturedetect.modelSelect(GESTURE_DETECTION, NA_MODEL, NA_MODEL, NA_MODEL, NA_MODEL, NA_MODEL, DEFAULT_PALMDETECT, DEFAULT_HANDLANDMARK);
  gesturedetect.begin();

  videoStreamerRGBGD.registerInput(Camera.getStream(CHANNELNN));
  videoStreamerRGBGD.setStackSize();
  videoStreamerRGBGD.setTaskPriority();
  videoStreamerRGBGD.registerOutput(gesturedetect);
  if (videoStreamerRGBGD.begin() != 0) {
    Serial.println("StreamIO link start failed");
  }

  Camera.channelBegin(CHANNELNN);
  Serial.println("AMB82 Hand Gesture Controller Ready.");
}

void loop() {
  if (millis() - lastHandSeen > 1500) {
    resetStates();
  }
  delay(50);
}