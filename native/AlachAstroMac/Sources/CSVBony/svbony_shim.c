#include "svbony_shim.h"
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>

struct svb_lib {
    void *dl;
    int (*SVBGetNumOfConnectedCameras)(void);
    int (*SVBGetCameraInfo)(svb_info *, int);
    int (*SVBGetCameraProperty)(int, svb_property *);
    int (*SVBOpenCamera)(int);
    int (*SVBCloseCamera)(int);
    int (*SVBGetSensorPixelSize)(int, float *);
    int (*SVBGetNumOfControls)(int, int *);
    int (*SVBGetControlCaps)(int, int, svb_caps *);
    int (*SVBGetControlValue)(int, int, long *, int *);
    int (*SVBSetControlValue)(int, int, long, int);
    int (*SVBSetOutputImageType)(int, int);
    int (*SVBSetROIFormat)(int, int, int, int, int, int);
    int (*SVBSetCameraMode)(int, int);
    int (*SVBStartVideoCapture)(int);
    int (*SVBStopVideoCapture)(int);
    int (*SVBGetVideoData)(int, unsigned char *, long, int);
    int (*SVBGetDroppedFrames)(int, int *);
    const char *(*SVBGetSDKVersion)(void);
    int (*SVBSetAutoSaveParam)(int, int);   // optional
};

svb_lib *svb_load(const char *path, char *err, int errlen) {
    void *dl = dlopen(path, RTLD_NOW | RTLD_LOCAL);
    if (!dl) { snprintf(err, errlen, "%s", dlerror()); return NULL; }
    svb_lib *l = calloc(1, sizeof *l);
    l->dl = dl;
#define S(f) l->f = dlsym(dl, #f); if (!l->f) { snprintf(err, errlen, "missing %s in the SDK", #f); dlclose(dl); free(l); return NULL; }
    S(SVBGetNumOfConnectedCameras) S(SVBGetCameraInfo) S(SVBGetCameraProperty) S(SVBOpenCamera) S(SVBCloseCamera)
    S(SVBGetSensorPixelSize) S(SVBGetNumOfControls) S(SVBGetControlCaps) S(SVBGetControlValue) S(SVBSetControlValue)
    S(SVBSetOutputImageType) S(SVBSetROIFormat) S(SVBSetCameraMode) S(SVBStartVideoCapture) S(SVBStopVideoCapture)
    S(SVBGetVideoData) S(SVBGetDroppedFrames) S(SVBGetSDKVersion)
#undef S
    l->SVBSetAutoSaveParam = dlsym(dl, "SVBSetAutoSaveParam");
    return l;   // kept for the life of the process
}

const char *svb_sdk_version(svb_lib *l) { return l ? l->SVBGetSDKVersion() : ""; }
int svb_count(svb_lib *l) { return l ? l->SVBGetNumOfConnectedCameras() : 0; }
int svb_info_at(svb_lib *l, int i, svb_info *p) { return l->SVBGetCameraInfo(p, i); }
int svb_property_of(svb_lib *l, int id, svb_property *p) { return l->SVBGetCameraProperty(id, p); }
int svb_open(svb_lib *l, int id) { return l->SVBOpenCamera(id); }
int svb_close(svb_lib *l, int id) { return l->SVBCloseCamera(id); }
int svb_pixel_size(svb_lib *l, int id, float *um) { return l->SVBGetSensorPixelSize(id, um); }
int svb_controls(svb_lib *l, int id, int *n) { return l->SVBGetNumOfControls(id, n); }
int svb_control_caps(svb_lib *l, int id, int i, svb_caps *c) { return l->SVBGetControlCaps(id, i, c); }
int svb_get(svb_lib *l, int id, int c, long *v) { int a = 0; return l->SVBGetControlValue(id, c, v, &a); }
int svb_set(svb_lib *l, int id, int c, long v) { return l->SVBSetControlValue(id, c, v, 0); }
int svb_image_type(svb_lib *l, int id, int t) { return l->SVBSetOutputImageType(id, t); }
int svb_roi(svb_lib *l, int id, int x, int y, int w, int h, int bin) { return l->SVBSetROIFormat(id, x, y, w, h, bin); }
int svb_mode_normal(svb_lib *l, int id) { return l->SVBSetCameraMode(id, 0); }
int svb_start(svb_lib *l, int id) { return l->SVBStartVideoCapture(id); }
int svb_stop(svb_lib *l, int id) { return l->SVBStopVideoCapture(id); }
int svb_read(svb_lib *l, int id, unsigned char *b, long n, int w) { return l->SVBGetVideoData(id, b, n, w); }
int svb_dropped(svb_lib *l, int id, int *n) { return l->SVBGetDroppedFrames(id, n); }
int svb_no_autosave(svb_lib *l, int id) { return l->SVBSetAutoSaveParam ? l->SVBSetAutoSaveParam(id, 0) : 0; }
