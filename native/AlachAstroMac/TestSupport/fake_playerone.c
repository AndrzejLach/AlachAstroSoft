// A fake Player One SDK for the camera contract checks (Phase 9d): exports the POA* calls the CPlayerOne shim uses
// and behaves like a 1944 x 1096 12-bit colour camera (GRBG Bayer, RAW8 / RAW16 full range, ROI width % 4 and
// height % 2 in binned pixels, bin 1-2, ~150 fps, changes refused while exposing). Not shipped:
// build_native_app.sh compiles it for the self-test and points DEROT_PLAYERONE_FAKE at it.
//   clang -dynamiclib -O2 -o libfakeplayerone.dylib fake_playerone.c
#include <math.h>
#include <stdint.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

enum { OK = 0, INVALID_INDEX, INVALID_ID, INVALID_CONFIG, INVALID_ARGU, NOT_OPENED, DEVICE_NOT_FOUND, OUT_OF_LIMIT,
       EXPOSURE_FAILED, TIMEOUT, SIZE_LESS, EXPOSING, POINTER, CONF_CANNOT_WRITE };

typedef struct {
    char cameraModelName[256]; char userCustomID[16]; int cameraID, maxWidth, maxHeight, bitDepth, isColorCamera,
    isHasST4Port, isHasCooler, isUSB3Speed, bayerPattern; double pixelSize; char SN[64]; char sensorModelName[32];
    char localPath[256]; int bins[8]; int imgFormats[8]; int isSupportHardBin, pID; char reserved[248];
} Props;
typedef union { long intValue; double floatValue; int boolValue; } Value;
typedef struct {
    int isSupportAuto, isWritable, isReadable, configID, valueType; Value maxValue, minValue, defaultValue;
    char szConfName[64]; char szDescription[128]; char reserved[64];
} Attr;

#define W 1944
#define H 1096
#define ID 7

static struct {
    int open, init, exposing, raw16, bin, flip;
    int x, y, w, h;
    long expo, gain, offset, usb;
    double next;
    uint64_t rng;
} cam;

static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }
static double rnd(void) {
    cam.rng ^= cam.rng << 13; cam.rng ^= cam.rng >> 7; cam.rng ^= cam.rng << 17;
    return (double)(cam.rng >> 11) / 9007199254740992.0;
}

const char *POAGetSDKVersion(void) { return "3.fake"; }
const char *POAGetErrorString(int e) {
    static const char *n[] = {"ok", "invalid index", "invalid id", "invalid config", "invalid argument", "not opened",
                              "device not found", "out of limit", "exposure failed", "timeout", "size less", "exposing",
                              "pointer", "config cannot write"};
    return e >= 0 && e < 14 ? n[e] : "error";
}
int POAGetCameraCount(void) { return 1; }

int POAGetCameraProperties(int i, Props *p) {
    if (i != 0) return INVALID_INDEX;
    memset(p, 0, sizeof *p);
    strcpy(p->cameraModelName, "Mars-C II FAKE");
    p->cameraID = ID; p->maxWidth = W; p->maxHeight = H; p->bitDepth = 12; p->isColorCamera = 1; p->isUSB3Speed = 1;
    p->bayerPattern = 2;   // GR
    p->pixelSize = 2.9;
    p->bins[0] = 1; p->bins[1] = 2;
    p->imgFormats[0] = 0; p->imgFormats[1] = 1; p->imgFormats[2] = -1;
    return OK;
}

int POAOpenCamera(int id) {
    if (id != ID) return INVALID_ID;
    memset(&cam, 0, sizeof cam);
    cam.open = 1; cam.bin = 1; cam.w = W; cam.h = H; cam.expo = 10000; cam.gain = 100; cam.offset = 10; cam.usb = 100;
    cam.rng = 88172645463325252ull;
    return OK;
}
int POAInitCamera(int id) { if (id != ID) return INVALID_ID; if (!cam.open) return NOT_OPENED; cam.init = 1; return OK; }
int POACloseCamera(int id) { if (id != ID) return INVALID_ID; cam.open = cam.init = cam.exposing = 0; return OK; }
#define READY if (id != ID) return INVALID_ID; if (!cam.open || !cam.init) return NOT_OPENED;

static Attr attr(int conf, int type, int writable, double mn, double mx, double df, const char *name) {
    Attr a; memset(&a, 0, sizeof a);
    a.configID = conf; a.valueType = type; a.isWritable = writable; a.isReadable = 1;
    if (type == 1) { a.minValue.floatValue = mn; a.maxValue.floatValue = mx; a.defaultValue.floatValue = df; }
    else { a.minValue.intValue = (long)mn; a.maxValue.intValue = (long)mx; a.defaultValue.intValue = (long)df; }
    strcpy(a.szConfName, name);
    return a;
}
int POAGetConfigsCount(int id, int *n) { READY *n = 6; return OK; }
int POAGetConfigAttributes(int id, int i, Attr *a) {
    READY
    switch (i) {
    case 0: *a = attr(0, 0, 1, 10, 2000000000, 10000, "Exposure"); return OK;
    case 1: *a = attr(1, 0, 1, 0, 500, 100, "Gain"); return OK;
    case 2: *a = attr(3, 1, 0, -50, 100, 20, "Temperature"); return OK;
    case 3: *a = attr(7, 0, 1, 0, 200, 10, "Offset"); return OK;
    case 4: *a = attr(28, 0, 1, 35, 100, 100, "USBBandwidthLimit"); return OK;
    case 5: *a = attr(26, 0, 1, 0, 2000, 0, "FrameLimit"); return OK;
    default: return INVALID_INDEX;
    }
}

int POASetConfig_M(int id, int conf, double v, int isAuto) {
    (void)isAuto; READY
    switch (conf) {
    case 0: if (v < 10 || v > 2e9) return OUT_OF_LIMIT; cam.expo = (long)v; return OK;
    case 1: if (v < 0 || v > 500) return OUT_OF_LIMIT; cam.gain = (long)v; return OK;
    case 3: return CONF_CANNOT_WRITE;
    case 7: if (v < 0 || v > 200) return OUT_OF_LIMIT; cam.offset = (long)v; return OK;
    case 22: case 23: case 24: case 25: cam.flip = conf - 22; return OK;
    case 26: return OK;
    case 28: if (v < 35 || v > 100) return OUT_OF_LIMIT; cam.usb = (long)v; return OK;
    default: return INVALID_CONFIG;
    }
}
int POAGetConfig(int id, int conf, Value *v, int *isAuto) {
    READY *isAuto = 0;
    switch (conf) {
    case 0: v->intValue = cam.expo; return OK;
    case 1: v->intValue = cam.gain; return OK;
    case 3: v->floatValue = 21.5; return OK;
    case 7: v->intValue = cam.offset; return OK;
    default: return INVALID_CONFIG;
    }
}

int POASetImageBin(int id, int b) {
    READY if (cam.exposing) return EXPOSING;
    if (b < 1 || b > 2) return INVALID_ARGU;
    cam.bin = b; cam.w = W / b / 4 * 4; cam.h = H / b / 2 * 2; cam.x = cam.y = 0;
    return OK;
}
int POASetImageFormat(int id, int f) { READY if (cam.exposing) return EXPOSING; if (f != 0 && f != 1) return INVALID_ARGU; cam.raw16 = f; return OK; }
int POASetImageSize(int id, int w, int h) {
    READY if (cam.exposing) return EXPOSING;
    if (w <= 0 || h <= 0 || w % 4 || h % 2 || w > W / cam.bin || h > H / cam.bin) return INVALID_ARGU;
    cam.w = w; cam.h = h;
    if (cam.x + w > W / cam.bin) cam.x = 0;
    if (cam.y + h > H / cam.bin) cam.y = 0;
    return OK;
}
int POASetImageStartPos(int id, int x, int y) {
    READY if (x < 0 || y < 0 || x + cam.w > W / cam.bin || y + cam.h > H / cam.bin) return INVALID_ARGU;
    cam.x = x; cam.y = y;
    return OK;
}
int POAStartExposure(int id, int single) { (void)single; READY if (cam.exposing) return EXPOSING; cam.exposing = 1; cam.next = now(); return OK; }
int POAStopExposure(int id) { READY cam.exposing = 0; return OK; }
int POAGetDroppedImagesCount(int id, int *n) { READY *n = 0; return OK; }

int POAGetImageData(int id, unsigned char *buf, long size, int waitMs) {
    READY if (!cam.exposing) return EXPOSURE_FAILED;
    long need = (long)cam.w * cam.h * (cam.raw16 ? 2 : 1);
    if (size < need) return SIZE_LESS;
    double period = fmax(cam.expo / 1e6, 1 / 150.0), wait = cam.next - now();
    if (wait > waitMs / 1000.0) { usleep(waitMs * 1000); return TIMEOUT; }
    if (wait > 0) usleep((useconds_t)(wait * 1e6));
    cam.next = fmax(cam.next + period, now() - period);
    for (int j = 0; j < cam.h; j++)
        for (int i = 0; i < cam.w; i++) {
            int sx = (cam.x + i) * cam.bin, sy = (cam.y + j) * cam.bin;
            if (cam.flip & 1) sx = W - 1 - sx;
            if (cam.flip & 2) sy = H - 1 - sy;
            double dx = sx - W / 2.0, dy = (sy - H / 2.0) / 0.93, r = sqrt(dx * dx + dy * dy);
            int ch = (sy & 1) == 0 ? ((sx & 1) == 0 ? 1 : 0) : ((sx & 1) == 0 ? 2 : 1);   // G R / B G
            double tint[3] = {1.0, 0.86, 0.62};
            double v = (r < 200 ? (0.75 + 0.2 * sin(dy * 0.05)) * tint[ch] : 0.02) * (cam.expo / 10000.0) * (cam.gain / 100.0);
            double full = cam.raw16 ? 65535.0 : 255.0;
            double out = v * 0.6 * full + cam.offset * (cam.raw16 ? 16 : 0.0625) + (rnd() - 0.5) * (cam.raw16 ? 400 : 2);
            out = out < 0 ? 0 : out > full ? full : out;
            if (cam.raw16) ((uint16_t *)buf)[j * cam.w + i] = (uint16_t)out; else buf[j * cam.w + i] = (uint8_t)out;
        }
    return OK;
}
