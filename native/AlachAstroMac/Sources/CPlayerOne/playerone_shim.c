#include "playerone_shim.h"
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>

struct poa_lib {
    void *dl;
    int (*POAGetCameraCount)(void);
    int (*POAGetCameraProperties)(int, poa_properties *);
    int (*POAOpenCamera)(int);
    int (*POAInitCamera)(int);
    int (*POACloseCamera)(int);
    int (*POAGetConfigsCount)(int, int *);
    int (*POAGetConfigAttributes)(int, int, poa_config_attributes *);
    int (*POASetConfig_M)(int, int, double, int);
    int (*POAGetConfig)(int, int, poa_value *, int *);
    int (*POASetImageSize)(int, int, int);
    int (*POASetImageBin)(int, int);
    int (*POASetImageStartPos)(int, int, int);
    int (*POASetImageFormat)(int, int);
    int (*POAStartExposure)(int, int);
    int (*POAStopExposure)(int);
    int (*POAGetImageData)(int, unsigned char *, long, int);
    int (*POAGetDroppedImagesCount)(int, int *);
    const char *(*POAGetSDKVersion)(void);
    const char *(*POAGetErrorString)(int);
};

poa_lib *poa_load(const char *path, char *err, int errlen) {
    void *dl = dlopen(path, RTLD_NOW | RTLD_LOCAL);
    if (!dl) { snprintf(err, errlen, "%s", dlerror()); return NULL; }
    poa_lib *l = calloc(1, sizeof *l);
    l->dl = dl;
#define S(f) l->f = dlsym(dl, #f); if (!l->f) { snprintf(err, errlen, "missing %s in the SDK", #f); dlclose(dl); free(l); return NULL; }
    S(POAGetCameraCount) S(POAGetCameraProperties) S(POAOpenCamera) S(POAInitCamera) S(POACloseCamera)
    S(POAGetConfigsCount) S(POAGetConfigAttributes) S(POASetConfig_M) S(POAGetConfig) S(POASetImageSize)
    S(POASetImageBin) S(POASetImageStartPos) S(POASetImageFormat) S(POAStartExposure) S(POAStopExposure)
    S(POAGetImageData) S(POAGetDroppedImagesCount) S(POAGetSDKVersion) S(POAGetErrorString)
#undef S
    return l;   // kept for the life of the process
}

const char *poa_sdk_version(poa_lib *l) { return l ? l->POAGetSDKVersion() : ""; }
const char *poa_error_string(poa_lib *l, int code) { return l ? l->POAGetErrorString(code) : ""; }
int poa_camera_count(poa_lib *l) { return l ? l->POAGetCameraCount() : 0; }
int poa_camera_properties(poa_lib *l, int i, poa_properties *p) { return l->POAGetCameraProperties(i, p); }
int poa_open(poa_lib *l, int id) { return l->POAOpenCamera(id); }
int poa_init(poa_lib *l, int id) { return l->POAInitCamera(id); }
int poa_close(poa_lib *l, int id) { return l->POACloseCamera(id); }
int poa_configs_count(poa_lib *l, int id, int *n) { return l->POAGetConfigsCount(id, n); }
int poa_config_attrs(poa_lib *l, int id, int i, poa_config_attributes *a) { return l->POAGetConfigAttributes(id, i, a); }
int poa_set_config(poa_lib *l, int id, int conf, double v) { return l->POASetConfig_M(id, conf, v, 0); }
int poa_get_config(poa_lib *l, int id, int conf, poa_value *v) { int a = 0; return l->POAGetConfig(id, conf, v, &a); }
int poa_set_size(poa_lib *l, int id, int w, int h) { return l->POASetImageSize(id, w, h); }
int poa_set_bin(poa_lib *l, int id, int b) { return l->POASetImageBin(id, b); }
int poa_set_start(poa_lib *l, int id, int x, int y) { return l->POASetImageStartPos(id, x, y); }
int poa_set_format(poa_lib *l, int id, int f) { return l->POASetImageFormat(id, f); }
int poa_start(poa_lib *l, int id) { return l->POAStartExposure(id, 0); }
int poa_stop(poa_lib *l, int id) { return l->POAStopExposure(id); }
int poa_get_image(poa_lib *l, int id, unsigned char *b, long n, int w) { return l->POAGetImageData(id, b, n, w); }
int poa_dropped(poa_lib *l, int id, int *n) { return l->POAGetDroppedImagesCount(id, n); }
