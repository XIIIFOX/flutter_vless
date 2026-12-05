// XRayStartPrivate pulls in gomobile's Objective-C exports. In SDKs with
// a desktop policy, the strong setter replaces this weak definition.
// Older SDKs retain Go's process defaults. Forcing the mobile 30 MiB
// budget here can cause continuous GC when routing data exceeds it.
__attribute__((weak)) void XRaySetDesktopVPNMemoryLimit(void) {}
__attribute__((weak)) void XRayRefreshDesktopMemoryLimit(void) {}
