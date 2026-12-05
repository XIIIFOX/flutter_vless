/* Research probe for the HEV 2.15.0 / lwIP 8c69dfbe Apple archive.
 * Call on the fixture coordinator after HEV main and its quit callback
 * have both returned, before starting another worker in this process.
 * Test only the list heads. The released library owns their storage.
 */
#ifndef FV_FIXTURE_MACOS_HEV_STOPPED_STATE_H
#define FV_FIXTURE_MACOS_HEV_STOPPED_STATE_H

#include <stdbool.h>
#include <stdio.h>

/* Private declarations match the pinned lwip/priv/tcp_priv.h and lwip/udp.h.
 * A release with incompatible internal symbols requires a new probe.
 */
struct tcp_pcb;
struct tcp_pcb_listen;
struct udp_pcb;
union tcp_listen_pcbs_t {
    struct tcp_pcb_listen *listen_pcbs;
    struct tcp_pcb *pcbs;
};
extern struct tcp_pcb *tcp_bound_pcbs;
extern union tcp_listen_pcbs_t tcp_listen_pcbs;
extern struct tcp_pcb *tcp_active_pcbs;
extern struct tcp_pcb *tcp_tw_pcbs;
extern struct udp_pcb *udp_pcbs;

static inline bool
fixture_report_hev_stopped_state(void)
{
    bool bound = tcp_bound_pcbs != NULL;
    bool listening = tcp_listen_pcbs.listen_pcbs != NULL;
    bool active = tcp_active_pcbs != NULL;
    bool time_wait = tcp_tw_pcbs != NULL;
    bool udp = udp_pcbs != NULL;
    fprintf(stderr,
            "MACOS_HEV_STOPPED_STATE={\"tcp_bound\":%s,\"tcp_listen\":%s,"
            "\"tcp_active\":%s,\"tcp_time_wait\":%s,\"udp\":%s}\n",
            bound ? "true" : "false", listening ? "true" : "false",
            active ? "true" : "false", time_wait ? "true" : "false",
            udp ? "true" : "false");
    fflush(stderr);
    return !(bound || listening || active || time_wait || udp);
}

#endif
