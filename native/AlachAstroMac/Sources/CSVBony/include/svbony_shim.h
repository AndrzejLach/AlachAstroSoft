// Runtime binding of SVBONY's camera SDK (libSVBCameraSDK). Not bundled (SVBONY publishes no redistribution
// terms): the app downloads SVBONY's own library for the user when an SVBONY camera is connected
// (CameraSDKInstaller.swift). dlopen into a function table, so a fake SDK (self-test) loads beside the real one.
// Struct layouts follow SVBCameraSDK.h (enums are C ints, `long` is 64-bit on arm64).
#ifndef SVBONY_SHIM_H
#define SVBONY_SHIM_H

typedef struct {
    char FriendlyName[32];
    char CameraSN[32];
    char PortType[32];
    unsigned int DeviceID;
    int CameraID;
} svb_info;

typedef struct {
    long MaxHeight;
    long MaxWidth;
    int IsColorCam;
    int BayerPattern;          // 0 RG, 1 BG, 2 GR, 3 GB
    int SupportedBins[16];     // end with 0
    int SupportedVideoFormat[8];   // 0 RAW8 ... 4 RAW16, 5 Y8, 9 Y16, -1 end
    int MaxBitDepth;
    int IsTriggerCam;
} svb_property;

typedef struct {
    char Name[64];
    long MaxValue;
    long MinValue;
    long DefaultValue;
    int IsAutoSupported;
    int IsWritable;
    int ControlType;
    char Unused[32];
} svb_caps;

typedef struct svb_lib svb_lib;

svb_lib *svb_load(const char *path, char *err, int errlen);
const char *svb_sdk_version(svb_lib *l);
int svb_count(svb_lib *l);
int svb_info_at(svb_lib *l, int index, svb_info *i);
int svb_property_of(svb_lib *l, int id, svb_property *p);
int svb_open(svb_lib *l, int id);
int svb_close(svb_lib *l, int id);
int svb_pixel_size(svb_lib *l, int id, float *um);
int svb_controls(svb_lib *l, int id, int *n);
int svb_control_caps(svb_lib *l, int id, int index, svb_caps *c);
int svb_get(svb_lib *l, int id, int control, long *v);
int svb_set(svb_lib *l, int id, int control, long v);
int svb_image_type(svb_lib *l, int id, int type);
int svb_roi(svb_lib *l, int id, int x, int y, int w, int h, int bin);
int svb_mode_normal(svb_lib *l, int id);
int svb_start(svb_lib *l, int id);
int svb_stop(svb_lib *l, int id);
int svb_read(svb_lib *l, int id, unsigned char *buf, long size, int waitMs);
int svb_dropped(svb_lib *l, int id, int *n);
int svb_no_autosave(svb_lib *l, int id);

#endif
