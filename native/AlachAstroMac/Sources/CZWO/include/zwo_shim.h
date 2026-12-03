// Minimal runtime binding of ZWO's ASI camera SDK (libASICamera2, MIT-style licence, see
// native/vendor/zwo/LICENSE-ZWO.txt). The library is loaded with dlopen at run time, so the app
// builds and runs without it (the Capture tab then offers only the simulated camera).
// Struct layouts follow ASICamera2.h v1.41 (enums are C ints, `long` is 64-bit on arm64).
#ifndef ZWO_SHIM_H
#define ZWO_SHIM_H

typedef struct {
    char Name[64];
    int CameraID;
    long MaxHeight;
    long MaxWidth;
    int IsColorCam;
    int BayerPattern;          // 0 RG, 1 BG, 2 GR, 3 GB
    int SupportedBins[16];
    int SupportedVideoFormat[8];  // 0 RAW8, 1 RGB24, 2 RAW16, 3 Y8, -1 end
    double PixelSize;
    int MechanicalShutter;
    int ST4Port;
    int IsCoolerCam;
    int IsUSB3Host;
    int IsUSB3Camera;
    float ElecPerADU;
    int BitDepth;
    int IsTriggerCam;
    char Unused[16];
} zwo_camera_info;

typedef struct {
    char Name[64];
    char Description[128];
    long MaxValue;
    long MinValue;
    long DefaultValue;
    int IsAutoSupported;
    int IsWritable;
    int ControlType;
    char Unused[32];
} zwo_control_caps;

/// Loads the library; 0 on success, else writes the reason into err.
int zwo_load(const char *path, char *err, int errlen);
int zwo_loaded(void);
const char *zwo_sdk_version(void);

int zwo_num_cameras(void);
int zwo_camera_property(int index, zwo_camera_info *info);
int zwo_open(int id);
int zwo_init(int id);
int zwo_close(int id);
int zwo_num_controls(int id, int *n);
int zwo_get_control_caps(int id, int index, zwo_control_caps *caps);
int zwo_get_control(int id, int type, long *value, int *autoOn);
int zwo_set_control(int id, int type, long value, int autoOn);
int zwo_set_roi(int id, int width, int height, int bin, int imgType);
int zwo_get_roi(int id, int *width, int *height, int *bin, int *imgType);
int zwo_set_start(int id, int x, int y);
int zwo_get_start(int id, int *x, int *y);
int zwo_dropped(int id, int *dropped);
int zwo_start_video(int id);
int zwo_stop_video(int id);
int zwo_get_video(int id, unsigned char *buf, long size, int waitMs);

#endif
