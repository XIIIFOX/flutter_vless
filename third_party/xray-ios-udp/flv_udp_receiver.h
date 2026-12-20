#ifndef FLV_UDP_RECEIVER_H
#define FLV_UDP_RECEIVER_H

#include <stddef.h>
#include <stdint.h>
#include <sys/socket.h>

/* Internal to the two static libraries in an iOS extension. One versioned
 * symbol selects the entire ABI. An older Xray leaves the HEV stub in place.
 * pop > 0 copies one frame, -1 is one synthetic EAGAIN, -2 is invalid.
 * A zero result starts a nonblocking socket read. Pair it with finish
 * exactly once, passing NULL on failure. No pointer outlives the call. */
struct fv_udp_receiver_v1 {
    uint64_t (*attach)(int fd);
    void (*retire)(uint64_t token);
    int (*pop)(uint64_t token, struct msghdr *msg);
    void (*finish)(uint64_t token, struct msghdr *msg, size_t actual);
};

const struct fv_udp_receiver_v1 *flv_udp_receiver_v1(void);

#endif
