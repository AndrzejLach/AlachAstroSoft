#include "qhy_shim.h"
#include <dlfcn.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>

struct qhy_lib {
    void *dl;
    uint32_t (*InitQHYCCDResource)(void);
    uint32_t (*ScanQHYCCD)(void);
    uint32_t (*GetQHYCCDId)(uint32_t, char *);
    uint32_t (*GetQHYCCDModel)(char *, char *);
    void *(*OpenQHYCCD)(char *);
    uint32_t (*CloseQHYCCD)(void *);
    uint32_t (*SetQHYCCDStreamMode)(void *, uint8_t);
    uint32_t (*InitQHYCCD)(void *);
    uint32_t (*IsQHYCCDControlAvailable)(void *, int);
    uint32_t (*GetQHYCCDParamMinMaxStep)(void *, int, double *, double *, double *);
    double (*GetQHYCCDParam)(void *, int);
    uint32_t (*SetQHYCCDParam)(void *, int, double);
    uint32_t (*GetQHYCCDChipInfo)(void *, double *, double *, uint32_t *, uint32_t *, double *, double *, uint32_t *);
    uint32_t (*SetQHYCCDResolution)(void *, uint32_t, uint32_t, uint32_t, uint32_t);
    uint32_t (*SetQHYCCDBinMode)(void *, uint32_t, uint32_t);
    uint32_t (*SetQHYCCDBitsMode)(void *, uint32_t);
    uint32_t (*GetQHYCCDMemLength)(void *);
    uint32_t (*BeginQHYCCDLive)(void *);
    uint32_t (*GetQHYCCDLiveFrame)(void *, uint32_t *, uint32_t *, uint32_t *, uint32_t *, uint8_t *);
    uint32_t (*StopQHYCCDLive)(void *);
    // optional
    uint32_t (*GetQHYCCDSDKVersion)(uint32_t *, uint32_t *, uint32_t *, uint32_t *);
    uint32_t (*OSXInitQHYCCDFirmwareArray)(void);
    uint32_t (*SetQHYCCDDebayerOnOff)(void *, bool);
    void (*EnableQHYCCDMessage)(bool);
    void (*SetQHYCCDLogLevel)(uint8_t);
};

qhy_lib *qhy_load(const char *path, char *err, int errlen) {
    void *dl = dlopen(path, RTLD_NOW | RTLD_LOCAL);
    if (!dl) { snprintf(err, errlen, "%s", dlerror()); return NULL; }
    qhy_lib *l = calloc(1, sizeof *l);
    l->dl = dl;
#define S(f) l->f = dlsym(dl, #f); if (!l->f) { snprintf(err, errlen, "missing %s in the SDK", #f); dlclose(dl); free(l); return NULL; }
    S(InitQHYCCDResource) S(ScanQHYCCD) S(GetQHYCCDId) S(GetQHYCCDModel) S(OpenQHYCCD) S(CloseQHYCCD)
    S(SetQHYCCDStreamMode) S(InitQHYCCD) S(IsQHYCCDControlAvailable) S(GetQHYCCDParamMinMaxStep) S(GetQHYCCDParam)
    S(SetQHYCCDParam) S(GetQHYCCDChipInfo) S(SetQHYCCDResolution) S(SetQHYCCDBinMode) S(SetQHYCCDBitsMode)
    S(GetQHYCCDMemLength) S(BeginQHYCCDLive) S(GetQHYCCDLiveFrame) S(StopQHYCCDLive)
#undef S
#define O(f) l->f = dlsym(dl, #f);
    O(GetQHYCCDSDKVersion) O(OSXInitQHYCCDFirmwareArray) O(SetQHYCCDDebayerOnOff) O(EnableQHYCCDMessage) O(SetQHYCCDLogLevel)
#undef O
    if (l->EnableQHYCCDMessage) l->EnableQHYCCDMessage(false);
    if (l->SetQHYCCDLogLevel) l->SetQHYCCDLogLevel(0);
    if (l->InitQHYCCDResource() != QHY_SUCCESS) {
        snprintf(err, errlen, "InitQHYCCDResource failed"); dlclose(dl); free(l); return NULL;
    }
    return l;   // kept for the life of the process
}

void qhy_sdk_version(qhy_lib *l, char *out, int n) {
    uint32_t y = 0, m = 0, d = 0, s = 0;
    if (l && l->GetQHYCCDSDKVersion && l->GetQHYCCDSDKVersion(&y, &m, &d, &s) == QHY_SUCCESS)
        snprintf(out, n, "%u.%u.%u", y, m, d);
    else snprintf(out, n, "%s", l ? "?" : "");
}
void qhy_firmware(qhy_lib *l) { if (l && l->OSXInitQHYCCDFirmwareArray) l->OSXInitQHYCCDFirmwareArray(); }
uint32_t qhy_scan(qhy_lib *l) { return l ? l->ScanQHYCCD() : 0; }
uint32_t qhy_id(qhy_lib *l, uint32_t i, char *id) { return l->GetQHYCCDId(i, id); }
uint32_t qhy_model(qhy_lib *l, char *id, char *model) { return l->GetQHYCCDModel(id, model); }
void *qhy_open(qhy_lib *l, char *id) { return l->OpenQHYCCD(id); }
uint32_t qhy_close(qhy_lib *l, void *h) { return l->CloseQHYCCD(h); }
uint32_t qhy_stream_mode(qhy_lib *l, void *h, uint8_t m) { return l->SetQHYCCDStreamMode(h, m); }
uint32_t qhy_init(qhy_lib *l, void *h) { return l->InitQHYCCD(h); }
uint32_t qhy_available(qhy_lib *l, void *h, int c) { return l->IsQHYCCDControlAvailable(h, c); }
uint32_t qhy_min_max_step(qhy_lib *l, void *h, int c, double *a, double *b, double *s) { return l->GetQHYCCDParamMinMaxStep(h, c, a, b, s); }
double qhy_get(qhy_lib *l, void *h, int c) { return l->GetQHYCCDParam(h, c); }
uint32_t qhy_set(qhy_lib *l, void *h, int c, double v) { return l->SetQHYCCDParam(h, c, v); }
uint32_t qhy_chip_info(qhy_lib *l, void *h, double *cw, double *ch, uint32_t *w, uint32_t *ht, double *pw, double *ph, uint32_t *bpp) {
    return l->GetQHYCCDChipInfo(h, cw, ch, w, ht, pw, ph, bpp);
}
uint32_t qhy_resolution(qhy_lib *l, void *h, uint32_t x, uint32_t y, uint32_t w, uint32_t ht) { return l->SetQHYCCDResolution(h, x, y, w, ht); }
uint32_t qhy_bin(qhy_lib *l, void *h, uint32_t bx, uint32_t by) { return l->SetQHYCCDBinMode(h, bx, by); }
uint32_t qhy_bits(qhy_lib *l, void *h, uint32_t b) { return l->SetQHYCCDBitsMode(h, b); }
uint32_t qhy_debayer(qhy_lib *l, void *h, int on) { return l->SetQHYCCDDebayerOnOff ? l->SetQHYCCDDebayerOnOff(h, on != 0) : QHY_SUCCESS; }
uint32_t qhy_mem_length(qhy_lib *l, void *h) { return l->GetQHYCCDMemLength(h); }
uint32_t qhy_begin_live(qhy_lib *l, void *h) { return l->BeginQHYCCDLive(h); }
uint32_t qhy_live_frame(qhy_lib *l, void *h, uint32_t *w, uint32_t *ht, uint32_t *bpp, uint32_t *ch, uint8_t *buf) {
    return l->GetQHYCCDLiveFrame(h, w, ht, bpp, ch, buf);
}
uint32_t qhy_stop_live(qhy_lib *l, void *h) { return l->StopQHYCCDLive(h); }
