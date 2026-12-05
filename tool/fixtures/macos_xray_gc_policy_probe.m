#import <Foundation/Foundation.h>
#import "XRay.objc.h"

#ifndef FLVLESS_DESKTOP_BUDGET_MIB
#define FLVLESS_DESKTOP_BUDGET_MIB 192
#endif

static void require(BOOL condition, NSString *message) {
    if (!condition) {
        fprintf(stderr, "%s\n", message.UTF8String);
        exit(EXIT_FAILURE);
    }
}

static void requirePolicy(NSString *expected) {
    NSString *actual = XRayGetRuntimeMemoryPolicy();
    printf("%s\n", actual.UTF8String);
    require([actual isEqualToString:expected], @"Effective memory policy differs");
}

#if defined(FLVLESS_VERIFY_RUNTIME_METRICS)
static void requireMetrics(NSNumber *gogc, NSNumber *memoryLimit) {
    NSString *reported = XRayGetDesktopVPNRuntimeMetrics();
    NSData *encoded = [reported dataUsingEncoding:NSUTF8StringEncoding];
    id decoded = [NSJSONSerialization JSONObjectWithData:encoded options:0 error:NULL];
    require([decoded isKindOfClass:[NSDictionary class]], @"Runtime metrics JSON missing");
    NSDictionary *metrics = decoded;
    for (NSString *key in @[@"gomaxprocs", @"goroutines", @"runtime_memory_bytes", @"heap_live_bytes",
                             @"heap_goal_bytes", @"heap_allocated_total_bytes", @"gc_cycles",
                             @"gc_limiter_last_enabled_cycle", @"gc_mark_assist_cpu_seconds",
                             @"gc_mark_dedicated_cpu_seconds", @"go_cpu_total_seconds"]) {
        require([metrics[key] isKindOfClass:[NSNumber class]], [@"Missing runtime metric " stringByAppendingString:key]);
    }
    require([metrics[@"gogc"] isEqualToNumber:gogc], @"Metrics GC percent differs");
    require([metrics[@"memory_limit_bytes"] isEqualToNumber:memoryLimit], @"Metrics memory budget differs");
    require([metrics[@"gomaxprocs"] unsignedLongLongValue] > 0, @"Metrics GOMAXPROCS missing");
    printf("runtime_metrics=%s\n", reported.UTF8String);
}
#endif

int main(void) {
    @autoreleasepool {
        NSString *version = XRayGetVersion();
        printf("xray=%s\n", version.UTF8String);
        require([version isEqualToString:@"26.11.9"], @"Xray version differs");
        require(XRayRoutingCapability() == 1, @"Missing native routing");
        require(XRayDarwinInterfaceBindingCapability() == 1, @"Missing Darwin interface binding");
        require(XRayXdriveLifetimeCapability() == 2, @"Missing xDrive lifetime capability");
        require(XRayGeodataLifetimeCapability() == 1, @"Missing geodata lifetime capability");
        XRaySetMemoryLimit();
        requirePolicy(@"gogc=10 gomemlimit_bytes=31457280");
#if defined(FLVLESS_VERIFY_RUNTIME_METRICS)
        requireMetrics(@10, @31457280);
#endif
        XRaySetDesktopVPNMemoryLimit();
        XRayRefreshDesktopMemoryLimit();
        const unsigned long long desktopBudget = FLVLESS_DESKTOP_BUDGET_MIB * 1024ULL * 1024;
        requirePolicy([NSString stringWithFormat:@"gogc=100 gomemlimit_bytes=%llu", desktopBudget]);
#if defined(FLVLESS_VERIFY_RUNTIME_METRICS)
        requireMetrics(@100, @(desktopBudget));
#endif
        XRaySetMemoryLimit();
        XRayRefreshDesktopMemoryLimit();
        requirePolicy(@"gogc=10 gomemlimit_bytes=31457280");
#if defined(FLVLESS_VERIFY_RUNTIME_METRICS)
        requireMetrics(@10, @31457280);
#endif
    }
}
