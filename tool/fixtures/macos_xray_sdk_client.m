// Test client for measure_macos_xray_gc.py. Link against the same static
// archive as the Packet Tunnel. Only a synthetic loopback config is supplied.
#import <Foundation/Foundation.h>
#import "XRay.objc.h"

static void sample(NSTimeInterval start) {
    printf("SDK_METRICS={\"elapsed_s\":%.3f,\"runtime\":%s}\n",
           NSProcessInfo.processInfo.systemUptime - start, XRayGetDesktopVPNRuntimeMetrics().UTF8String);
    fflush(stdout);
}

int main(int argc, char **argv) {
    @autoreleasepool {
        NSString *version = XRayGetVersion();
        if (argc == 2 && strcmp(argv[1], "version") == 0) {
            printf("Xray %s macOS embedded SDK fixture\n", version.UTF8String);
            return 0;
        }
        if (argc != 4 || strcmp(argv[1], "run") || strcmp(argv[2], "-config")) return 2;
        NSString *mode = NSProcessInfo.processInfo.environment[@"FLVLESS_SDK_REFRESH"];
        BOOL refresh = [mode isEqualToString:@"on"];
        if (!refresh && ![mode isEqualToString:@"off"]) return 2;
        XRaySetDesktopVPNMemoryLimit();
        @autoreleasepool {
            NSString *assets = NSProcessInfo.processInfo.environment[@"XRAY_LOCATION_ASSET"];
            NSData *config = [NSData dataWithContentsOfFile:@(argv[3])];
            NSError *error = nil;
            if (!assets || !config || !XRaySetAssetLocation(assets, &error) ||
                !XRayStartPrivate(config, nil, &error)) return 1;
        }
        NSTimeInterval start = NSProcessInfo.processInfo.systemUptime;
        sample(start);
        if (refresh) XRayRefreshDesktopMemoryLimit();
        printf("Xray %s started\n", version.UTF8String);
        fflush(stdout);
        // Both legs wake and sample at the provider's two-second cadence.
        while (true) {
            [NSThread sleepForTimeInterval:2];
            @autoreleasepool {
                if (refresh) XRayRefreshDesktopMemoryLimit();
                sample(start);
            }
        }
    }
}
