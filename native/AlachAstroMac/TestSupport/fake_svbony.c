// A fake SVBONY SDK for the camera contract checks (Phase 9f): exports the SVB* calls the CSVBony shim uses and
// behaves like a 1936 x 1096 12-bit colour camera (BGGR, RAW8 / RAW16, ROI width % 8 and height % 2 in binned
// pixels, bin 1-2, ~150 fps, changes refused while capturing). Not shipped: build_native_app.sh compiles it for
// the self-test and points DEROT_SVBONY_FAKE at it.
//   clang -dynamiclib -O2 -o libfakesvbony.dylib fake_svbony.c
#include <math.h>
#include <stdint.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

enum { OK = 0, INVALID_INDEX, INVALID_ID, INVALID_CONTROL_TYPE, CAMERA_CLOSED, CAMERA_REMOVED, INVALID_PATH,
       INVALID_FILEFORMAT, INVALID_SIZE, INVALID_IMGTYPE, OUTOF_BOUNDARY, TIMEOUT, INVALID_SEQUENCE,
       BUFFER_TOO_SMALL, VIDEO_MODE_ACTIVE, EXPOSURE_IN_PROGRESS, GENERAL_ERROR };

typedef struct { char FriendlyName[32]; char CameraSN[32]; char PortType[32]; unsigned int DeviceID; int CameraID; } Info;
typedef struct {
    long MaxHeight, MaxWidth; int IsColorCam, BayerPattern; int SupportedBins[16]; int SupportedVideoFormat[8];
    int MaxBitDepth, IsTriggerCam;
} Prop;
typedef struct {
    char Name[64]; long MaxValue, MinValue, DefaultValue; int IsAutoSupported, IsWritable, ControlType; char Unused[32];
} Caps;

#define W 1936
#define H 1096
#define ID 3

static struct {
    int open, capturing, raw16, bin, flip;
    int x, y, w, h;
    long expo, gain, black;
    double next;
    uint64_t rng;
} cam;

static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }
static double rnd(void) {
    cam.rng ^= cam.rng << 13; cam.rng ^= cam.rng >> 7; cam.rng ^= cam.rng << 17;
    return (double)(cam.rng >> 11) / 9007199254740992.0;
}

const char *SVBGetSDKVersion(void) { return "1.fake"; }
int SVBGetNumOfConnectedCameras(void) { return 1; }
int SVBGetCameraInfo(Info *p, int i) {
    if (i != 0) return INVALID_INDEX;
    memset(p, 0, sizeof *p);
    strcpy(p->FriendlyName, "SV705C FAKE"); strcpy(p->PortType, "USB3.0"); p->CameraID = ID;
    return OK;
}
int SVBGetCameraProperty(int id, Prop *p) {
    if (id != ID) return INVALID_ID;
    memset(p, 0, sizeof *p);
    p->MaxWidth = W; p->MaxHeight = H; p->IsColorCam = 1; p->BayerPattern = 1;   // BG
    p->SupportedBins[0] = 1; p->SupportedBins[1] = 2;
    p->SupportedVideoFormat[0] = 0; p->SupportedVideoFormat[1] = 4; p->SupportedVideoFormat[2] = -1;
    p->MaxBitDepth = 12;
    return OK;
}
int SVBOpenCamera(int id) {
    if (id != ID) return INVALID_ID;
    memset(&cam, 0, sizeof cam);
    cam.open = 1; cam.bin = 1; cam.w = W; cam.h = H; cam.expo = 10000; cam.gain = 100; cam.black = 10;
    cam.rng = 88172645463325252ull;
    return OK;
}
int SVBCloseCamera(int id) { if (id != ID) return INVALID_ID; cam.open = cam.capturing = 0; return OK; }
#define READY if (id != ID) return INVALID_ID; if (!cam.open) return CAMERA_CLOSED;
int SVBGetSensorPixelSize(int id, float *um) { READY *um = 2.9f; return OK; }
int SVBSetAutoSaveParam(int id, int on) { READY (void)on; return OK; }
int SVBSetCameraMode(int id, int mode) { READY return mode == 0 ? OK : GENERAL_ERROR; }

static Caps caps(int type, long mn, long mx, long df, int writable, const char *name) {
    Caps c; memset(&c, 0, sizeof c);
    c.ControlType = type; c.MinValue = mn; c.MaxValue = mx; c.DefaultValue = df; c.IsWritable = writable;
    strcpy(c.Name, name);
    return c;
}
int SVBGetNumOfControls(int id, int *n) { READY *n = 6; return OK; }
int SVBGetControlCaps(int id, int i, Caps *c) {
    READY
    switch (i) {
    case 0: *c = caps(0, 0, 720, 100, 1, "Gain"); return OK;
    case 1: *c = caps(1, 29, 2000000000, 10000, 1, "Exposure"); return OK;
    case 2: *c = caps(7, 0, 3, 0, 1, "Flip"); return OK;
    case 3: *c = caps(13, 0, 255, 10, 1, "BlackLevel"); return OK;
    case 4: *c = caps(16, -500, 1000, 200, 0, "CurrentTemperature"); return OK;
    case 5: *c = caps(8, 0, 2, 2, 1, "FrameSpeedMode"); return OK;
    default: return INVALID_INDEX;
    }
}
int SVBSetControlValue(int id, int type, long v, int isAuto) {
    (void)isAuto; READY
    switch (type) {
    case 0: if (v < 0 || v > 720) return GENERAL_ERROR; cam.gain = v; return OK;
    case 1: if (v < 29 || v > 2000000000) return GENERAL_ERROR; cam.expo = v; return OK;
    case 7: if (v < 0 || v > 3) return GENERAL_ERROR; cam.flip = (int)v; return OK;
    case 13: if (v < 0 || v > 255) return GENERAL_ERROR; cam.black = v; return OK;
    case 8: return OK;
    default: return INVALID_CONTROL_TYPE;
    }
}
int SVBGetControlValue(int id, int type, long *v, int *isAuto) {
    READY *isAuto = 0;
    switch (type) {
    case 0: *v = cam.gain; return OK;
    case 1: *v = cam.expo; return OK;
    case 13: *v = cam.black; return OK;
    case 16: *v = 215; return OK;
    default: return INVALID_CONTROL_TYPE;
    }
}
int SVBSetOutputImageType(int id, int t) { READY if (cam.capturing) return VIDEO_MODE_ACTIVE; if (t != 0 && t != 4) return INVALID_IMGTYPE; cam.raw16 = t == 4; return OK; }
int SVBSetROIFormat(int id, int x, int y, int w, int h, int bin) {
    READY if (cam.capturing && (w != cam.w || h != cam.h || bin != cam.bin)) return VIDEO_MODE_ACTIVE;
    if (bin < 1 || bin > 2) return INVALID_SIZE;
    if (w <= 0 || h <= 0 || w % 8 || h % 2 || w > W / bin || h > H / bin) return INVALID_SIZE;
    if (x < 0 || y < 0 || x + w > W / bin || y + h > H / bin) return OUTOF_BOUNDARY;
    cam.x = x; cam.y = y; cam.w = w; cam.h = h; cam.bin = bin;
    return OK;
}
int SVBStartVideoCapture(int id) { READY if (cam.capturing) return VIDEO_MODE_ACTIVE; cam.capturing = 1; cam.next = now(); return OK; }
int SVBStopVideoCapture(int id) { READY cam.capturing = 0; return OK; }
int SVBGetDroppedFrames(int id, int *n) { READY *n = 0; return OK; }

int SVBGetVideoData(int id, unsigned char *buf, long size, int waitMs) {
    READY if (!cam.capturing) return INVALID_SEQUENCE;
    long need = (long)cam.w * cam.h * (cam.raw16 ? 2 : 1);
    if (size < need) return BUFFER_TOO_SMALL;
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
            int ch = (sy & 1) == 0 ? ((sx & 1) == 0 ? 2 : 1) : ((sx & 1) == 0 ? 1 : 0);   // B G / G R
            double tint[3] = {0.86, 1.0, 0.62};
            double v = (r < 200 ? (0.75 + 0.2 * sin(dy * 0.05)) * tint[ch] : 0.02) * (cam.expo / 10000.0) * (cam.gain / 100.0);
            double full = cam.raw16 ? 65535.0 : 255.0;
            double out = v * 0.6 * full + cam.black * (cam.raw16 ? 16 : 0.0625) + (rnd() - 0.5) * (cam.raw16 ? 400 : 2);
            out = out < 0 ? 0 : out > full ? full : out;
            if (cam.raw16) ((uint16_t *)buf)[j * cam.w + i] = (uint16_t)out; else buf[j * cam.w + i] = (uint8_t)out;
        }
    return OK;
}
