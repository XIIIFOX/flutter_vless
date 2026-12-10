/* Exercise construction failure and teardown before SOCKS/ring creation.
 * No tunnel worker is started and no host sockets are created. The full
 * forwarding fixture separately checks ring lifetime through TCP EOF. */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <hev-task-mutex.h>
#include <lwip/init.h>
#include <lwip/tcp.h>
#include "hev-main.h"
#include "hev-socks5-session-tcp.h"

static void check_stats(uint64_t expected_created, uint64_t expected_destroyed,
                        uint64_t expected_peak)
{
    uint64_t created, destroyed, live, peak, ring, ring_peak;
    fv_hev_tcp_session_stats(&created, &destroyed, &live, &peak, &ring, &ring_peak);
    assert(created == expected_created && destroyed == expected_destroyed);
    assert(live == created - destroyed && peak == expected_peak);
    assert(ring == 0 && ring_peak == 0);
}

int main(void)
{
    HevTaskMutex mutex;
    lwip_init();
    assert(hev_task_mutex_init(&mutex) == 0);
    check_stats(0, 0, 0);
    struct tcp_pcb *rejected = tcp_new_ip_type(IPADDR_TYPE_ANY);
    assert(rejected != NULL);
    rejected->local_ip.type = IPADDR_TYPE_ANY;
    assert(hev_socks5_session_tcp_new(rejected, &mutex) == NULL);
    tcp_abort(rejected);
    check_stats(0, 0, 0);
    for (unsigned i = 0; i < 100; ++i) {
        struct tcp_pcb *first_pcb = tcp_new_ip_type(IPADDR_TYPE_V4);
        struct tcp_pcb *other_pcb = tcp_new_ip_type(IPADDR_TYPE_V6);
        assert(first_pcb && other_pcb);
        HevSocks5SessionTCP *first = hev_socks5_session_tcp_new(first_pcb, &mutex);
        HevSocks5SessionTCP *other = hev_socks5_session_tcp_new(other_pcb, &mutex);
        assert(first && other);
        check_stats(2*i+2, 2*i, 2);
        hev_object_unref(HEV_OBJECT(other));
        check_stats(2*i+2, 2*i+1, 2);
        hev_object_unref(HEV_OBJECT(first));
        check_stats(2*i+2, 2*i+2, 2);
    }
    puts("PASS rejected TCP constructor and 200 pre-splice session teardowns");
    return 0;
}
