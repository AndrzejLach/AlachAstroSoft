#include "zwo_shim.h"
#include <dlfcn.h>
#include <stdio.h>
#include <string.h>

#define FN(name, ret, ...) typedef ret (*name##_t)(__VA_ARGS__); static name##_t p_##name;
FN(ASIGetNumOfConnectedCameras, int, void)
FN(ASIGetCameraProperty, int, zwo_camera_info *, int)
FN(ASIOpenCamera, int, int)
FN(ASIInitCamera, int, int)
FN(ASICloseCamera, int, int)
FN(ASIGetNumOfControls, int, int, int *)
FN(ASIGetControlCaps, int, int, int, zwo_control_caps *)
FN(ASIGetControlValue, int, int, int, long *, int *)
FN(ASISetControlValue, int, int, int, long, int)
FN(ASISetROIFormat, int, int, int, int, int, int)
FN(ASIGetROIFormat, int, int, int *, int *, int *, int *)
FN(ASISetStartPos, int, int, int, int)
FN(ASIGetStartPos, int, int, int *, int *)
FN(ASIGetDroppedFrames, int, int, int *)
FN(ASIStartVideoCapture, int, int)
FN(ASIStopVideoCapture, int, int)
FN(ASIGetVideoData, int, int, unsigned char *, long, int)
FN(ASIGetSDKVersion, char *, void)

static void *lib;

#define LOAD(name) p_##name = (name##_t)dlsym(lib, #name); \
    if (!p_##name) { snprintf(err, errlen, "missing %s in the SDK", #name); return 2; }

int zwo_load(const char *path, char *err, int errlen) {
    if (lib) return 0;
    void *h = dlopen(path, RTLD_NOW | RTLD_LOCAL);
    if (!h) { snprintf(err, errlen, "%s", dlerror()); return 1; }
    lib = h;
    LOAD(ASIGetNumOfConnectedCameras) LOAD(ASIGetCameraProperty) LOAD(ASIOpenCamera)
    LOAD(ASIInitCamera) LOAD(ASICloseCamera) LOAD(ASIGetNumOfControls) LOAD(ASIGetControlCaps)
    LOAD(ASIGetControlValue) LOAD(ASISetControlValue) LOAD(ASISetROIFormat) LOAD(ASIGetROIFormat)
    LOAD(ASISetStartPos) LOAD(ASIGetStartPos) LOAD(ASIGetDroppedFrames) LOAD(ASIStartVideoCapture)
    LOAD(ASIStopVideoCapture) LOAD(ASIGetVideoData) LOAD(ASIGetSDKVersion)
    return 0;
}

int zwo_loaded(void) { return lib != 0 && p_ASIGetSDKVersion != 0; }
const char *zwo_sdk_version(void) { return zwo_loaded() ? p_ASIGetSDKVersion() : ""; }

#define GUARD if (!zwo_loaded()) return 16;   /* ASI_ERROR_GENERAL_ERROR */
int zwo_num_cameras(void) { return zwo_loaded() ? p_ASIGetNumOfConnectedCameras() : 0; }
int zwo_camera_property(int i, zwo_camera_info *info) { GUARD return p_ASIGetCameraProperty(info, i); }
int zwo_open(int id) { GUARD return p_ASIOpenCamera(id); }
int zwo_init(int id) { GUARD return p_ASIInitCamera(id); }
int zwo_close(int id) { GUARD return p_ASICloseCamera(id); }
int zwo_num_controls(int id, int *n) { GUARD return p_ASIGetNumOfControls(id, n); }
int zwo_get_control_caps(int id, int i, zwo_control_caps *c) { GUARD return p_ASIGetControlCaps(id, i, c); }
int zwo_get_control(int id, int t, long *v, int *a) { GUARD return p_ASIGetControlValue(id, t, v, a); }
int zwo_set_control(int id, int t, long v, int a) { GUARD return p_ASISetControlValue(id, t, v, a); }
int zwo_set_roi(int id, int w, int h, int b, int t) { GUARD return p_ASISetROIFormat(id, w, h, b, t); }
int zwo_get_roi(int id, int *w, int *h, int *b, int *t) { GUARD return p_ASIGetROIFormat(id, w, h, b, t); }
int zwo_set_start(int id, int x, int y) { GUARD return p_ASISetStartPos(id, x, y); }
int zwo_get_start(int id, int *x, int *y) { GUARD return p_ASIGetStartPos(id, x, y); }
int zwo_dropped(int id, int *d) { GUARD return p_ASIGetDroppedFrames(id, d); }
int zwo_start_video(int id) { GUARD return p_ASIStartVideoCapture(id); }
int zwo_stop_video(int id) { GUARD return p_ASIStopVideoCapture(id); }
int zwo_get_video(int id, unsigned char *b, long s, int w) { GUARD return p_ASIGetVideoData(id, b, s, w); }
