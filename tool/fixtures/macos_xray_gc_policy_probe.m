#import <Foundation/Foundation.h>
#import "XRay.objc.h"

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
        XRaySetDesktopVPNMemoryLimit();
        requirePolicy(@"gogc=100 gomemlimit_bytes=100663296");
        XRaySetMemoryLimit();
        requirePolicy(@"gogc=10 gomemlimit_bytes=31457280");
    }
}
