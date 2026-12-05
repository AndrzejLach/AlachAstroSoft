#include "toupcam_shim.h"
#include <dlfcn.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef void *HCam;
typedef void (*event_cb)(unsigned, void *);

struct tp_lib {
    void *dl;
    const char *(*Version)(void);
    unsigned (*EnumV2)(tp_device *);
    HCam (*Open)(const char *);
    void (*Close)(HCam);
    int (*StartPullModeWithCallback)(HCam, event_cb, void *);
    int (*Stop)(HCam);
    int (*WaitImageV3)(HCam, unsigned, void *, int, int, int, tp_frameinfo *);
    int (*put_Option)(HCam, unsigned, int);
    int (*get_Option)(HCam, unsigned, int *);
    int (*put_eSize)(HCam, unsigned);
    int (*put_Roi)(HCam, unsigned, unsigned, unsigned, unsigned);
    int (*put_ExpoTime)(HCam, unsigned);
    int (*get_ExpTimeRange)(HCam, unsigned *, unsigned *, unsigned *);
    int (*put_ExpoAGain)(HCam, unsigned short);
    int (*get_ExpoAGainRange)(HCam, unsigned short *, unsigned short *, unsigned short *);
    int (*put_AutoExpoEnable)(HCam, int);
    int (*put_HFlip)(HCam, int);
    int (*put_VFlip)(HCam, int);
    int (*get_Temperature)(HCam, short *);
    int (*get_RawFormat)(HCam, unsigned *, unsigned *);
    int (*get_MaxBitDepth)(HCam);
    int (*get_SerialNumber)(HCam, char *);
};

struct tp_cam {
    tp_lib *l;
    HCam h;
    atomic_int failed;   // set by the event callback: disconnected / error
};

#define E_TIMEOUT_ ((int)0x8001011f)
#define E_PENDING_ ((int)0x8000000a)
#define E_POINTER_ ((int)0x80004003)

static void *sym(void *dl, const char *prefix, const char *name, int *missing, char *err, int errlen) {
    char full[96];
    snprintf(full, sizeof full, "%s_%s", prefix, name);
    void *p = dlsym(dl, full);
    if (!p && !*missing) { *missing = 1; snprintf(err, errlen, "missing %s in the SDK", full); }
    return p;
}

tp_lib *tp_load(const char *path, const char *prefix, char *err, int errlen) {
    void *dl = dlopen(path, RTLD_NOW | RTLD_LOCAL);
    if (!dl) { snprintf(err, errlen, "%s", dlerror()); return NULL; }
    tp_lib *l = calloc(1, sizeof *l);
    int miss = 0;
    l->dl = dl;
#define S(f) l->f = sym(dl, prefix, #f, &miss, err, errlen);
    S(Version) S(EnumV2) S(Open) S(Close) S(StartPullModeWithCallback) S(Stop) S(WaitImageV3)
    S(put_Option) S(get_Option) S(put_eSize) S(put_Roi) S(put_ExpoTime) S(get_ExpTimeRange)
    S(put_ExpoAGain) S(get_ExpoAGainRange) S(put_AutoExpoEnable) S(put_HFlip) S(put_VFlip)
    S(get_Temperature) S(get_RawFormat) S(get_MaxBitDepth) S(get_SerialNumber)
#undef S
    if (miss) { dlclose(dl); free(l); return NULL; }
    return l;   // kept for the life of the process, like the SDK's own globals
}

const char *tp_version(tp_lib *l) { return l ? l->Version() : ""; }
unsigned tp_enum(tp_lib *l, tp_device *arr) { return l ? l->EnumV2(arr) : 0; }

tp_cam *tp_open(tp_lib *l, const char *id) {
    if (!l) return NULL;
    HCam h = l->Open(id);
    if (!h) return NULL;
    tp_cam *c = calloc(1, sizeof *c);
    c->l = l; c->h = h;
    return c;
}

void tp_close(tp_cam *c) {
    if (!c) return;
    c->l->Close(c->h);
    free(c);
}

static void on_event(unsigned ev, void *ctx) {
    tp_cam *c = ctx;
    if (ev == 0x0080 || ev == 0x0081 || ev == 0x0082) atomic_store(&c->failed, 1);  // error, disconnected, no frame
}

int tp_start(tp_cam *c) { atomic_store(&c->failed, 0); return c->l->StartPullModeWithCallback(c->h, on_event, c); }
int tp_stop(tp_cam *c) { return c->l->Stop(c->h); }

int tp_wait(tp_cam *c, unsigned waitMs, void *buf, tp_frameinfo *info) {
    if (atomic_load(&c->failed)) return 2;
    int r = c->l->WaitImageV3(c->h, waitMs, buf, 0, 0, 0, info);
    if (r >= 0) return 0;
    if (r == E_TIMEOUT_ || r == E_PENDING_) return atomic_load(&c->failed) ? 2 : 1;
    return r;
}

int tp_put_option(tp_cam *c, unsigned o, int v) { return c->l->put_Option(c->h, o, v); }
int tp_get_option(tp_cam *c, unsigned o, int *v) { return c->l->get_Option(c->h, o, v); }
int tp_put_esize(tp_cam *c, unsigned i) { return c->l->put_eSize(c->h, i); }
int tp_put_roi(tp_cam *c, unsigned x, unsigned y, unsigned w, unsigned h) { return c->l->put_Roi(c->h, x, y, w, h); }
int tp_put_expo_time(tp_cam *c, unsigned us) { return c->l->put_ExpoTime(c->h, us); }
int tp_expo_time_range(tp_cam *c, unsigned *a, unsigned *b, unsigned *d) { return c->l->get_ExpTimeRange(c->h, a, b, d); }
int tp_put_gain(tp_cam *c, unsigned short g) { return c->l->put_ExpoAGain(c->h, g); }
int tp_gain_range(tp_cam *c, unsigned short *a, unsigned short *b, unsigned short *d) { return c->l->get_ExpoAGainRange(c->h, a, b, d); }
int tp_put_auto_expo(tp_cam *c, int m) { return c->l->put_AutoExpoEnable(c->h, m); }
int tp_put_hflip(tp_cam *c, int on) { return c->l->put_HFlip(c->h, on); }
int tp_put_vflip(tp_cam *c, int on) { return c->l->put_VFlip(c->h, on); }
int tp_get_temperature(tp_cam *c, short *t) { return c->l->get_Temperature(c->h, t); }
int tp_raw_format(tp_cam *c, unsigned *f, unsigned *b) { return c->l->get_RawFormat(c->h, f, b); }
int tp_max_bitdepth(tp_cam *c) { return c->l->get_MaxBitDepth(c->h); }
int tp_serial(tp_cam *c, char sn[32]) { return c->l->get_SerialNumber(c->h, sn); }
