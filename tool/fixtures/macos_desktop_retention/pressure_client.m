// Test client for measure_macos_xray_gc.py. Link against the same static
// archive as the Packet Tunnel. Only a synthetic loopback config is supplied.
#import <Foundation/Foundation.h>
#import <mach/mach.h>
#import "XRay.objc.h"

static long long requiredSeconds(NSString *value) {
    if (!value) return -1;
    const char *input = value.UTF8String;
    char *end = NULL;
    long long seconds = strtoll(input, &end, 10);
    return end != input && *end == '\0' && seconds >= 4 && seconds <= 3540 ? seconds : -1;
}

static void sample(NSTimeInterval start, long long retained) {
    task_vm_info_data_t vm = {0};
    mach_msg_type_number_t count = TASK_VM_INFO_COUNT;
    kern_return_t status = task_info(mach_task_self(), TASK_VM_INFO, (task_info_t)&vm, &count);
    char footprint[32] = "null";
    if (status == KERN_SUCCESS && count >= TASK_VM_INFO_REV1_COUNT) {
        snprintf(footprint, sizeof(footprint), "%llu", (unsigned long long)vm.phys_footprint);
    }
    printf("SDK_METRICS={\"elapsed_s\":%.3f,\"wall_ms\":%.0f,\"fixture_retained_bytes\":%lld,"
           "\"phys_footprint_bytes\":%s,\"runtime\":%s}\n",
           NSProcessInfo.processInfo.systemUptime - start, NSDate.date.timeIntervalSince1970 * 1000,
           retained, footprint, XRayGetDesktopVPNRuntimeMetrics().UTF8String);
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
        NSDictionary *environment = NSProcessInfo.processInfo.environment;
        long long ramp = requiredSeconds(environment[@"FLVLESS_PRESSURE_RAMP_S"]);
        long long drop = requiredSeconds(environment[@"FLVLESS_PRESSURE_DROP_S"]);
        if (ramp < 0 || drop < ramp + 48) return 2;
        XRaySetDesktopVPNMemoryLimit();
        @autoreleasepool {
            NSString *assets = NSProcessInfo.processInfo.environment[@"XRAY_LOCATION_ASSET"];
            NSData *config = [NSData dataWithContentsOfFile:@(argv[3])];
            NSError *error = nil;
            if (!assets || !config || !XRaySetAssetLocation(assets, &error) ||
                !XRayStartPrivate(config, nil, &error)) return 1;
        }
        NSTimeInterval start = NSProcessInfo.processInfo.systemUptime;
        long long slabs = 0;
        long long retained = 0;
        sample(start, retained);
        if (refresh) XRayRefreshDesktopMemoryLimit();
        printf("Xray %s started\n", version.UTF8String);
        fflush(stdout);
        // Both legs wake and sample at the provider's two-second cadence.
        while (true) {
            [NSThread sleepForTimeInterval:2];
            @autoreleasepool {
                double elapsed = NSProcessInfo.processInfo.systemUptime - start;
                long long target = 0;
                if (elapsed >= ramp && elapsed < drop) {
                    target = MIN(6, 1 + (long long)(elapsed - ramp) / 8);
                }
                if (target != slabs) {
                    retained = XRaySetDesktopRetentionFixtureSlabs(target);
                    if (retained < 0) return 1;
                    slabs = target;
                }
                if (refresh) XRayRefreshDesktopMemoryLimit();
                sample(start, retained);
            }
        }
    }
}
