// Runtime binding of QHYCCD's camera SDK (libqhyccd). Not bundled (QHY publishes no redistribution terms):
// the app downloads QHY's own library for the user when a QHY camera is connected (CameraSDKInstaller.swift).
// Loaded with dlopen into a function table, so the app builds and runs without it, and a fake SDK
// (self-test) can be loaded beside the real one. Signatures follow qhyccd.h (SDK 2026).
#ifndef QHY_SHIM_H
#define QHY_SHIM_H
#include <stdint.h>

typedef struct qhy_lib qhy_lib;
#define QHY_SUCCESS 0u
#define QHY_ERROR 0xFFFFFFFFu

/// Loads the library and initialises the SDK (quiet logs, firmware for cameras that need it); NULL on failure.
qhy_lib *qhy_load(const char *path, char *err, int errlen);
void qhy_sdk_version(qhy_lib *l, char *out, int outlen);
/// Uploads firmware to cameras that wait for it (built into the SDK); they reconnect a moment later.
void qhy_firmware(qhy_lib *l);
uint32_t qhy_scan(qhy_lib *l);
uint32_t qhy_id(qhy_lib *l, uint32_t index, char *id);          // id: 64 bytes
uint32_t qhy_model(qhy_lib *l, char *id, char *model);          // model: 64 bytes
void *qhy_open(qhy_lib *l, char *id);
uint32_t qhy_close(qhy_lib *l, void *h);
uint32_t qhy_stream_mode(qhy_lib *l, void *h, uint8_t mode);    // 1 = live
uint32_t qhy_init(qhy_lib *l, void *h);
uint32_t qhy_available(qhy_lib *l, void *h, int control);
uint32_t qhy_min_max_step(qhy_lib *l, void *h, int control, double *mn, double *mx, double *step);
double qhy_get(qhy_lib *l, void *h, int control);
uint32_t qhy_set(qhy_lib *l, void *h, int control, double value);
uint32_t qhy_chip_info(qhy_lib *l, void *h, double *chipw, double *chiph, uint32_t *w, uint32_t *ht,
                       double *pixw, double *pixh, uint32_t *bpp);
uint32_t qhy_resolution(qhy_lib *l, void *h, uint32_t x, uint32_t y, uint32_t w, uint32_t ht);
uint32_t qhy_bin(qhy_lib *l, void *h, uint32_t bx, uint32_t by);
uint32_t qhy_bits(qhy_lib *l, void *h, uint32_t bits);
uint32_t qhy_debayer(qhy_lib *l, void *h, int on);
uint32_t qhy_mem_length(qhy_lib *l, void *h);
uint32_t qhy_begin_live(qhy_lib *l, void *h);
uint32_t qhy_live_frame(qhy_lib *l, void *h, uint32_t *w, uint32_t *ht, uint32_t *bpp, uint32_t *channels, uint8_t *buf);
uint32_t qhy_stop_live(qhy_lib *l, void *h);

#endif
