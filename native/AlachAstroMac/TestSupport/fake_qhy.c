// A fake QHYCCD SDK for the camera contract checks (Phase 9e): exports the calls the CQHY shim uses and behaves
// like a 1920 x 1080 12-bit colour camera in live mode (RGGB, 8 / 16 bit, bin 1-2, ROI in binned pixels,
// GetQHYCCDLiveFrame returns QHYCCD_ERROR until the next frame is due, ~150 fps). Not shipped:
// build_native_app.sh compiles it for the self-test and points DEROT_QHY_FAKE at it.
//   clang -dynamiclib -O2 -o libfakeqhy.dylib fake_qhy.c
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <time.h>

#define OK 0u
#define ERR 0xFFFFFFFFu
#define W 1920
#define H 1080
static char fake_handle;

static struct {
    int open, init, live, bits, bin;
    uint32_t x, y, w, h;
    double expo, gain, offset, next;
    uint64_t rng;
} cam;

static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }
static double rnd(void) {
    cam.rng ^= cam.rng << 13; cam.rng ^= cam.rng >> 7; cam.rng ^= cam.rng << 17;
    return (double)(cam.rng >> 11) / 9007199254740992.0;
}

uint32_t InitQHYCCDResource(void) { return OK; }
uint32_t ScanQHYCCD(void) { return 1; }
uint32_t GetQHYCCDId(uint32_t i, char *id) { if (i != 0) return ERR; strcpy(id, "QHY462C-FAKE0001"); return OK; }
uint32_t GetQHYCCDModel(char *id, char *model) { (void)id; strcpy(model, "QHY462C"); return OK; }
void *OpenQHYCCD(char *id) {
    if (strcmp(id, "QHY462C-FAKE0001") != 0 || cam.open) return NULL;
    memset(&cam, 0, sizeof cam);
    cam.open = 1; cam.bits = 8; cam.bin = 1; cam.w = W; cam.h = H; cam.expo = 10000; cam.gain = 20; cam.offset = 10;
    cam.rng = 88172645463325252ull;
    return &fake_handle;
}
#define READY(h) if ((h) != &fake_handle || !cam.open) return ERR;
uint32_t CloseQHYCCD(void *h) { READY(h) cam.open = cam.init = cam.live = 0; return OK; }
uint32_t SetQHYCCDStreamMode(void *h, uint8_t m) { READY(h) return m == 1 ? OK : ERR; }
uint32_t InitQHYCCD(void *h) { READY(h) cam.init = 1; return OK; }

uint32_t IsQHYCCDControlAvailable(void *h, int c) {
    READY(h)
    switch (c) {
    case 6: case 7: case 8: case 14: case 22: case 34: case 35: case 55: return OK;
    case 20: return 4;   // BAYER_RG
    default: return ERR;
    }
}
uint32_t GetQHYCCDParamMinMaxStep(void *h, int c, double *mn, double *mx, double *st) {
    READY(h)
    switch (c) {
    case 6: *mn = 0; *mx = 100; *st = 1; return OK;
    case 7: *mn = 0; *mx = 255; *st = 1; return OK;
    case 8: *mn = 1; *mx = 3600e6; *st = 1; return OK;
    default: return ERR;
    }
}
double GetQHYCCDParam(void *h, int c) {
    if (h != &fake_handle || !cam.open) return ERR;
    switch (c) {
    case 6: return cam.gain;
    case 7: return cam.offset;
    case 8: return cam.expo;
    case 14: return 18.5;
    case 55: return 12;
    default: return ERR;
    }
}
uint32_t SetQHYCCDParam(void *h, int c, double v) {
    READY(h)
    switch (c) {
    case 6: if (v < 0 || v > 100) return ERR; cam.gain = v; return OK;
    case 7: if (v < 0 || v > 255) return ERR; cam.offset = v; return OK;
    case 8: if (v < 1 || v > 3600e6) return ERR; cam.expo = v; return OK;
    default: return ERR;
    }
}
uint32_t GetQHYCCDChipInfo(void *h, double *cw, double *ch, uint32_t *w, uint32_t *ht, double *pw, double *ph, uint32_t *bpp) {
    READY(h) *cw = W * 0.0029; *ch = H * 0.0029; *w = W; *ht = H; *pw = 2.9; *ph = 2.9; *bpp = 16; return OK;
}
uint32_t SetQHYCCDBinMode(void *h, uint32_t bx, uint32_t by) {
    READY(h) if (cam.live || bx != by || bx < 1 || bx > 2) return ERR;
    cam.bin = (int)bx; cam.x = cam.y = 0; cam.w = W / bx; cam.h = H / bx; return OK;
}
uint32_t SetQHYCCDBitsMode(void *h, uint32_t b) { READY(h) if (cam.live || (b != 8 && b != 16)) return ERR; cam.bits = (int)b; return OK; }
uint32_t SetQHYCCDResolution(void *h, uint32_t x, uint32_t y, uint32_t w, uint32_t ht) {
    READY(h) if (cam.live || w == 0 || ht == 0 || x + w > (uint32_t)(W / cam.bin) || y + ht > (uint32_t)(H / cam.bin)) return ERR;
    cam.x = x; cam.y = y; cam.w = w; cam.h = ht; return OK;
}
uint32_t GetQHYCCDMemLength(void *h) { READY(h) return W * H * 2; }
uint32_t BeginQHYCCDLive(void *h) { READY(h) if (!cam.init) return ERR; cam.live = 1; cam.next = now(); return OK; }
uint32_t StopQHYCCDLive(void *h) { READY(h) cam.live = 0; return OK; }
uint32_t GetQHYCCDSDKVersion(uint32_t *y, uint32_t *m, uint32_t *d, uint32_t *s) { *y = 99; *m = 1; *d = 1; *s = 0; return OK; }
uint32_t SetQHYCCDDebayerOnOff(void *h, bool on) { READY(h) return on ? ERR : OK; }

uint32_t GetQHYCCDLiveFrame(void *h, uint32_t *w, uint32_t *ht, uint32_t *bpp, uint32_t *channels, uint8_t *buf) {
    READY(h) if (!cam.live) return ERR;
    double period = fmax(cam.expo / 1e6, 1 / 150.0);
    if (now() < cam.next) return ERR;
    cam.next = fmax(cam.next + period, now() - period);
    *w = cam.w; *ht = cam.h; *bpp = (uint32_t)cam.bits; *channels = 1;
    for (uint32_t j = 0; j < cam.h; j++)
        for (uint32_t i = 0; i < cam.w; i++) {
            int sx = (int)(cam.x + i) * cam.bin, sy = (int)(cam.y + j) * cam.bin;
            double dx = sx - W / 2.0, dy = (sy - H / 2.0) / 0.93, r = sqrt(dx * dx + dy * dy);
            int ch = (sy & 1) == 0 ? ((sx & 1) == 0 ? 0 : 1) : ((sx & 1) == 0 ? 1 : 2);   // R G / G B
            double tint[3] = {0.86, 1.0, 0.62};
            double v = (r < 200 ? (0.75 + 0.2 * sin(dy * 0.05)) * tint[ch] : 0.02) * (cam.expo / 10000.0) * (cam.gain / 20.0);
            double full = cam.bits == 16 ? 65535.0 : 255.0;
            double out = v * 0.6 * full + cam.offset * (cam.bits == 16 ? 16 : 0.0625) + (rnd() - 0.5) * (cam.bits == 16 ? 400 : 2);
            out = out < 0 ? 0 : out > full ? full : out;
            if (cam.bits == 16) ((uint16_t *)buf)[j * cam.w + i] = (uint16_t)out; else buf[j * cam.w + i] = (uint8_t)out;
        }
    return OK;
}
