// Runtime binding of the ToupTek camera SDK family (toupcam, altaircam, omegonprocam, ogmacam,
// starshootg, mallincam, nncam: one API, the brand's prefix on every symbol, LGPL notice).
// Each brand library is loaded with dlopen and its "<Prefix>_Xxx" symbols resolved into a table,
// so several brands can be loaded at once and the app builds and runs without any of them.
// Struct layouts follow toupcam.h v60 on macOS (char strings, 64-bit pointers).
#ifndef TOUPCAM_SHIM_H
#define TOUPCAM_SHIM_H

#define TP_MAX 128

typedef struct {
    unsigned width;
    unsigned height;
} tp_resolution;

typedef struct {
    const char *name;
    unsigned long long flag;
    unsigned maxspeed;
    unsigned preview;
    unsigned still;
    unsigned maxfanspeed;
    unsigned ioctrol;
    float xpixsz;
    float ypixsz;
    tp_resolution res[16];
} tp_model;

typedef struct {
    char displayname[64];
    char id[64];
    const tp_model *model;
} tp_device;

typedef struct {
    unsigned width;
    unsigned height;
    unsigned flag;
    unsigned seq;
    unsigned long long timestamp;
    unsigned shutterseq;
    unsigned expotime;
    unsigned short expogain;
    unsigned short blacklevel;
} tp_frameinfo;

typedef struct tp_lib tp_lib;     // one loaded brand library
typedef struct tp_cam tp_cam;     // one open camera

/// Loads `path` and resolves "<prefix>_..." symbols; NULL on failure with the reason in err.
tp_lib *tp_load(const char *path, const char *prefix, char *err, int errlen);
const char *tp_version(tp_lib *l);
unsigned tp_enum(tp_lib *l, tp_device *arr);

/// Opens by enumeration id and starts nothing; NULL if it cannot (busy, gone).
tp_cam *tp_open(tp_lib *l, const char *id);
void tp_close(tp_cam *c);
/// Pull mode with an internal event callback (disconnect / error are remembered for tp_wait).
int tp_start(tp_cam *c);
int tp_stop(tp_cam *c);
/// Waits up to waitMs for a raw frame into buf; 0 = frame, 1 = timeout, negative HRESULT on error,
/// 2 = camera disconnected or failed (seen by the event callback).
int tp_wait(tp_cam *c, unsigned waitMs, void *buf, tp_frameinfo *info);

int tp_put_option(tp_cam *c, unsigned opt, int value);
int tp_get_option(tp_cam *c, unsigned opt, int *value);
int tp_put_esize(tp_cam *c, unsigned index);
int tp_put_roi(tp_cam *c, unsigned x, unsigned y, unsigned w, unsigned h);
int tp_put_expo_time(tp_cam *c, unsigned us);
int tp_expo_time_range(tp_cam *c, unsigned *mn, unsigned *mx, unsigned *df);
int tp_put_gain(tp_cam *c, unsigned short percent);
int tp_gain_range(tp_cam *c, unsigned short *mn, unsigned short *mx, unsigned short *df);
int tp_put_auto_expo(tp_cam *c, int mode);
int tp_put_hflip(tp_cam *c, int on);
int tp_put_vflip(tp_cam *c, int on);
int tp_get_temperature(tp_cam *c, short *tenths);
int tp_raw_format(tp_cam *c, unsigned *fourcc, unsigned *bits);
int tp_max_bitdepth(tp_cam *c);
int tp_serial(tp_cam *c, char sn[32]);

#endif
