// Runtime binding of Player One Astronomy's camera SDK (libPlayerOneCamera, permissive licence, see
// native/vendor/playerone/LICENSE-playerone.txt). Loaded with dlopen into a function table, so the app
// builds and runs without it, and a fake SDK (self-test) can be loaded beside the real one.
// Struct layouts follow PlayerOneCamera.h v3.x (enums are C ints, `long` is 64-bit on arm64).
#ifndef PLAYERONE_SHIM_H
#define PLAYERONE_SHIM_H

typedef struct {
    char cameraModelName[256];
    char userCustomID[16];
    int cameraID;
    int maxWidth;
    int maxHeight;
    int bitDepth;
    int isColorCamera;
    int isHasST4Port;
    int isHasCooler;
    int isUSB3Speed;
    int bayerPattern;          // 0 RG, 1 BG, 2 GR, 3 GB, -1 mono
    double pixelSize;
    char SN[64];
    char sensorModelName[32];
    char localPath[256];
    int bins[8];               // end with 0
    int imgFormats[8];         // 0 RAW8, 1 RAW16, 2 RGB24, 3 MONO8, -1 end
    int isSupportHardBin;
    int pID;
    char reserved[248];
} poa_properties;

typedef union {
    long intValue;
    double floatValue;
    int boolValue;
} poa_value;

typedef struct {
    int isSupportAuto;
    int isWritable;
    int isReadable;
    int configID;
    int valueType;             // 0 int, 1 float, 2 bool
    poa_value maxValue;
    poa_value minValue;
    poa_value defaultValue;
    char szConfName[64];
    char szDescription[128];
    char reserved[64];
} poa_config_attributes;

typedef struct poa_lib poa_lib;

/// Loads the library; NULL on failure with the reason in err.
poa_lib *poa_load(const char *path, char *err, int errlen);
const char *poa_sdk_version(poa_lib *l);
const char *poa_error_string(poa_lib *l, int code);

int poa_camera_count(poa_lib *l);
int poa_camera_properties(poa_lib *l, int index, poa_properties *p);
int poa_open(poa_lib *l, int id);
int poa_init(poa_lib *l, int id);
int poa_close(poa_lib *l, int id);
int poa_configs_count(poa_lib *l, int id, int *n);
int poa_config_attrs(poa_lib *l, int id, int index, poa_config_attributes *a);
int poa_set_config(poa_lib *l, int id, int conf, double value);   // POASetConfig_M: int, float and bool configs
int poa_get_config(poa_lib *l, int id, int conf, poa_value *value);
int poa_set_size(poa_lib *l, int id, int w, int h);
int poa_set_bin(poa_lib *l, int id, int bin);
int poa_set_start(poa_lib *l, int id, int x, int y);
int poa_set_format(poa_lib *l, int id, int fmt);
int poa_start(poa_lib *l, int id);           // video mode
int poa_stop(poa_lib *l, int id);
int poa_get_image(poa_lib *l, int id, unsigned char *buf, long size, int waitMs);
int poa_dropped(poa_lib *l, int id, int *n);

#endif
