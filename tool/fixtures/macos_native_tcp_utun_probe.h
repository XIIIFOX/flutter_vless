/* Private bridge to Darwin SDK structures for the hosted Intel fixture. */
#include "macos_hev_stopped_state.h"
#include <arpa/inet.h>
#include <unistd.h>
#include <libproc.h>
#include <malloc/malloc.h>
#ifdef MACOS_CHURN_GO_DIAGNOSTICS
#import <Foundation/Foundation.h>
#include "macos_churn_vm.h"
// Exports of the test-only gomobile overlay. The vendored CXRay shim
// deliberately describes the public SDK and has no intervention API.
extern NSString *_Nonnull XRayGetChurnRuntimeMetrics(void);
extern NSString *_Nonnull XRayRunChurnMemoryDiagnostic(NSString *_Nonnull action);
extern NSString *_Nonnull XRayWriteChurnHeapProfile(NSString *_Nonnull path);
#endif

static inline int fixture_churn_memory(uint64_t *rss, uint64_t *footprint,
                                       uint64_t *malloc_used, uint64_t *malloc_reserved) {
    struct rusage_info_v2 usage = {0};
    if (proc_pid_rusage(getpid(), RUSAGE_INFO_V2, (rusage_info_t *)&usage) != 0) return -1;
    malloc_statistics_t zones = {0};
    malloc_zone_statistics(NULL, &zones);
    *rss = usage.ri_resident_size;
    *footprint = usage.ri_phys_footprint;
    *malloc_used = zones.size_in_use;
    *malloc_reserved = zones.size_allocated;
    return 0;
}
#include <errno.h>
#include <fcntl.h>
#include <ifaddrs.h>
#include <net/if.h>
#include <net/if_utun.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/kern_control.h>
#include <sys/socket.h>
#include <sys/sys_domain.h>
#include <sys/sysctl.h>
#include <unistd.h>

static inline bool fixture_native_supported_arch(void) {
#if defined(__x86_64__) || defined(__arm64__)
    int translated = 0;
    size_t size = sizeof(translated);
    if (sysctlbyname("sysctl.proc_translated", &translated, &size, NULL, 0) == 0)
        return translated == 0;
    return errno == ENOENT;
#else
    return false;
#endif
}

static inline bool fixture_addresses_unowned(uint32_t source, uint32_t target) {
    struct ifaddrs *interfaces = NULL;
    if (getifaddrs(&interfaces) != 0) return false;
    bool free = true;
    for (struct ifaddrs *item = interfaces; item && free; item = item->ifa_next) {
        const struct sockaddr *addresses[2] = {
            item->ifa_addr, (item->ifa_flags & IFF_POINTOPOINT) ? item->ifa_dstaddr : NULL
        };
        for (size_t i = 0; i < 2; ++i) {
            if (!addresses[i] || addresses[i]->sa_family != AF_INET) continue;
            uint32_t address = ((const struct sockaddr_in *)addresses[i])->sin_addr.s_addr;
            if (address == source || address == target) free = false;
        }
    }
    freeifaddrs(interfaces);
    return free;
}

static inline int fixture_open_utun(char name[IFNAMSIZ]) {
    int fd = socket(PF_SYSTEM, SOCK_DGRAM, SYSPROTO_CONTROL);
    if (fd < 0) return -1;
    struct ctl_info query = {0};
    strlcpy(query.ctl_name, UTUN_CONTROL_NAME, sizeof(query.ctl_name));
    if (ioctl(fd, CTLIOCGINFO, &query) == 0) {
        struct sockaddr_ctl address = {
            .sc_len = sizeof(address), .sc_family = AF_SYSTEM, .ss_sysaddr = AF_SYS_CONTROL,
            .sc_id = query.ctl_id, .sc_unit = 0,
        };
        socklen_t capacity = IFNAMSIZ;
        if (connect(fd, (const struct sockaddr *)&address, sizeof(address)) == 0 &&
            getsockopt(fd, SYSPROTO_CONTROL, UTUN_OPT_IFNAME, name, &capacity) == 0 &&
            fcntl(fd, F_SETFL, O_NONBLOCK) == 0 && fcntl(fd, F_SETFD, FD_CLOEXEC) == 0) {
            return fd;
        }
    }
    int error = errno;
    close(fd);
    errno = error;
    return -1;
}
