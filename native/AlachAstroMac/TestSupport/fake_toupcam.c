// A fake ToupTek-family SDK for the camera contract checks (Phase 9c): exports the Toupcam_* calls the
// CToupcam shim uses and behaves like a 1920 x 1080 12-bit colour camera (GBRG Bayer, LSB-aligned 16-bit
// data, no zero-padding option, ROI with even values, digital binning, about 150 fps). Not shipped:
// build_native_app.sh compiles it next to the build and points DEROT_TOUPTEK_FAKE at it for the self-test.
//   clang -dynamiclib -O2 -o libfaketoupcam.dylib fake_toupcam.c
#include <math.h>
#include <stdint.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#define E_UNEXPECTED ((int)0x8000ffff)
#define E_NOTIMPL ((int)0x80004001)
#define E_INVALIDARG ((int)0x80070057)
#define E_TIMEOUT ((int)0x8001011f)

typedef struct { unsigned width, height; } Res;
typedef struct {
    const char *name; unsigned long long flag; unsigned maxspeed, preview, still, maxfanspeed, ioctrol;
    float xpixsz, ypixsz; Res res[16];
} Model;
typedef struct { char displayname[64]; char id[64]; const Model *model; } Dev;
typedef struct {
    unsigned width, height, flag, seq; unsigned long long timestamp;
    unsigned shutterseq, expotime; unsigned short expogain, blacklevel;
} FrameInfo;

// RAW12 | USB30 | GETTEMPERATURE; colour (no MONO flag)
static const Model model = {"ATR585C-FAKE", 0x2000 | 0x40 | 0x400, 2, 1, 0, 0, 0, 2.9f, 2.9f, {{1920, 1080}}};

typedef struct {
    int open, running, raw, bits16, bin, black, hflip, vflip;
    unsigned x, y, w, h, expo, seq;
    unsigned short gain;
    double next;
    uint64_t rng;
} Cam;
static Cam cam;

static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }
static double rnd(void) {
    cam.rng ^= cam.rng << 13; cam.rng ^= cam.rng >> 7; cam.rng ^= cam.rng << 17;
    return (double)(cam.rng >> 11) / 9007199254740992.0;
}

const char *Toupcam_Version(void) { return "60.0.fake"; }

unsigned Toupcam_EnumV2(Dev *arr) {
    if (arr) {
        memset(arr, 0, sizeof *arr);
        strcpy(arr[0].displayname, "Fake ATR585C");
        strcpy(arr[0].id, "fake-1");
        arr[0].model = &model;
    }
    return 1;
}

void *Toupcam_Open(const char *id) {
    if (!id || strcmp(id, "fake-1") != 0 || cam.open) return 0;
    memset(&cam, 0, sizeof cam);
    cam.open = 1; cam.bin = 1; cam.w = 1920; cam.h = 1080; cam.expo = 20000; cam.gain = 100; cam.rng = 88172645463325252ull;
    return &cam;
}

void Toupcam_Close(void *h) { (void)h; cam.open = 0; cam.running = 0; }

int Toupcam_StartPullModeWithCallback(void *h, void (*cb)(unsigned, void *), void *ctx) {
    (void)h; (void)cb; (void)ctx;
    if (cam.running) return E_UNEXPECTED;
    cam.running = 1; cam.next = now();
    return 0;
}

int Toupcam_Stop(void *h) { (void)h; cam.running = 0; return 0; }

static unsigned short pixel(unsigned sx, unsigned sy, int bits16) {
    // a banded disc in the middle of the sensor, colour by the GBRG cell, brightness by exposure x gain
    double dx = sx - 960.0, dy = (sy - 540.0) / 0.93, r = sqrt(dx * dx + dy * dy);
    int ch = (sy & 1) == 0 ? ((sx & 1) == 0 ? 1 : 2) : ((sx & 1) == 0 ? 0 : 1);   // G B / R G
    double tint[3] = {1.0, 0.86, 0.62};
    double v = r < 200 ? (0.75 + 0.2 * sin(dy * 0.05)) * tint[ch] : 0.02;
    v *= (cam.expo / 20000.0) * (cam.gain / 100.0);
    double full = bits16 ? 4095.0 : 255.0;
    double out = v * 0.6 * full + cam.black + (rnd() - 0.5) * (bits16 ? 24 : 2);
    return (unsigned short)(out < 0 ? 0 : out > full ? full : out);
}

int Toupcam_WaitImageV3(void *h, unsigned waitMS, void *buf, int still, int bits, int pitch, FrameInfo *fi) {
    (void)h; (void)still; (void)bits; (void)pitch;
    if (!cam.running) return E_UNEXPECTED;
    double period = fmax(cam.expo / 1e6, 1 / 150.0), wait = cam.next - now();
    if (wait > waitMS / 1000.0) { usleep(waitMS * 1000); return E_TIMEOUT; }
    if (wait > 0) usleep((useconds_t)(wait * 1e6));
    cam.next = fmax(cam.next + period, now() - period);
    unsigned ow = cam.w / cam.bin, oh = cam.h / cam.bin;
    for (unsigned j = 0; j < oh; j++)
        for (unsigned i = 0; i < ow; i++) {
            unsigned sx = cam.x + i * cam.bin, sy = cam.y + j * cam.bin;
            if (cam.hflip) sx = 1919 - sx;
            if (cam.vflip) sy = 1079 - sy;
            unsigned short v = pixel(sx, sy, cam.bits16);
            if (cam.bits16) ((uint16_t *)buf)[j * ow + i] = v; else ((uint8_t *)buf)[j * ow + i] = (uint8_t)v;
        }
    memset(fi, 0, sizeof *fi);
    fi->width = ow; fi->height = oh; fi->seq = ++cam.seq; fi->flag = 1; fi->expotime = cam.expo; fi->expogain = cam.gain;
    return 0;
}

int Toupcam_put_Option(void *h, unsigned opt, int v) {
    (void)h;
    switch (opt) {
    case 0x04: cam.raw = v; return 0;
    case 0x06: if (cam.running) return E_UNEXPECTED; cam.bits16 = v != 0; return 0;
    case 0x0b: return v == 0 ? 0 : E_NOTIMPL;
    case 0x15: if (v < 0 || v > (cam.bits16 ? 31 * 16 : 31)) return E_INVALIDARG; cam.black = v; return 0;
    case 0x17:
        if (cam.running) return E_UNEXPECTED;
        if (v == 1) { cam.bin = 1; return 0; }
        if ((v & 0x80) && (v & 0x7f) >= 2 && (v & 0x7f) <= 4) { cam.bin = v & 0x7f; return 0; }
        return E_INVALIDARG;
    case 0x2e: return v >= 1 && v <= 100 ? 0 : E_INVALIDARG;
    default: return E_NOTIMPL;   // incl. 0x78 zero padding: data stays LSB-aligned
    }
}

int Toupcam_get_Option(void *h, unsigned opt, int *v) {
    (void)h;
    if (opt == 0x2e) { *v = 100; return 0; }
    return E_NOTIMPL;
}

int Toupcam_put_eSize(void *h, unsigned i) { (void)h; return i == 0 ? 0 : E_INVALIDARG; }

int Toupcam_put_Roi(void *h, unsigned x, unsigned y, unsigned w, unsigned hh) {
    (void)h;
    if ((x | y | w | hh) & 1 || w < 8 || hh < 8 || x + w > 1920 || y + hh > 1080) return E_INVALIDARG;
    cam.x = x; cam.y = y; cam.w = w; cam.h = hh;
    return 0;
}

int Toupcam_put_ExpoTime(void *h, unsigned t) { (void)h; if (t < 10 || t > 60000000) return E_INVALIDARG; cam.expo = t; return 0; }
int Toupcam_get_ExpTimeRange(void *h, unsigned *a, unsigned *b, unsigned *d) { (void)h; *a = 10; *b = 60000000; *d = 20000; return 0; }
int Toupcam_put_ExpoAGain(void *h, unsigned short g) { (void)h; if (g < 100 || g > 5000) return E_INVALIDARG; cam.gain = g; return 0; }
int Toupcam_get_ExpoAGainRange(void *h, unsigned short *a, unsigned short *b, unsigned short *d) { (void)h; *a = 100; *b = 5000; *d = 100; return 0; }
int Toupcam_put_AutoExpoEnable(void *h, int m) { (void)h; (void)m; return 0; }
int Toupcam_put_HFlip(void *h, int on) { (void)h; cam.hflip = on; return 0; }
int Toupcam_put_VFlip(void *h, int on) { (void)h; cam.vflip = on; return 0; }
int Toupcam_get_Temperature(void *h, short *t) { (void)h; *t = 215; return 0; }
int Toupcam_get_RawFormat(void *h, unsigned *fourcc, unsigned *bpp) {
    (void)h; *fourcc = 'G' | ('B' << 8) | ('R' << 16) | ((unsigned)'G' << 24); *bpp = cam.bits16 ? 12 : 8; return 0;
}
int Toupcam_get_MaxBitDepth(void *h) { (void)h; return 12; }
int Toupcam_get_SerialNumber(void *h, char *sn) { (void)h; strcpy(sn, "FAKE0001"); return 0; }
