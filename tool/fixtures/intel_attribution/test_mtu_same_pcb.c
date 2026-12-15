/* Offline HEV scheduler, real lwIP ACK and timeout processing on one PCB.
 * Capture every datagram in memory. No sockets, worker or host interfaces. */
#include <sys/uio.h>
#include <sys/socket.h>
#include <unistd.h>
static ssize_t capture_writev(int, const struct iovec *, int);
static ssize_t pressure(int, const void *, size_t, int);
#define FV_BATCH_SEND pressure
#define writev capture_writev
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wsign-compare"
#pragma clang diagnostic ignored "-Wunused-parameter"
#include "hev-socks5-tunnel.c"
#pragma clang diagnostic pop
#include <lwip/init.h>
#include <lwip/inet_chksum.h>
#undef writev

enum { BASE = 100, MSS = 7960, FAKE_FD = 17000 };
static HevSocks5SessionTCP flow;
static unsigned order[16], delivered, direct, released, rto, limited;
static uint8_t payload[MSS * 5];

static void capture_ip(const uint8_t *packet, unsigned len)
{
    assert(len == 40 + MSS && packet[0] == 0x45 && packet[9] == 6);
    uint32_t seq;
    memcpy(&seq, packet + 24, 4);
    unsigned offset = ntohl(seq) - BASE;
    assert(offset % MSS == 0 && offset <= 4 * MSS);
    assert(!memcmp(packet + 40, payload + offset, MSS));
    assert(delivered < 16);
    order[delivered++] = offset / MSS + 1;
}

static ssize_t capture_writev(int fd, const struct iovec *iov, int count)
{
    assert(fd == FAKE_FD);
    uint8_t raw[8004];
    unsigned n = 0;
    for (int i = 0; i < count; ++i) {
        assert(n + iov[i].iov_len <= sizeof(raw));
        memcpy(raw + n, iov[i].iov_base, iov[i].iov_len);
        n += iov[i].iov_len;
    }
    assert(n == sizeof(raw));
    direct++;
    capture_ip(raw + 4, n - 4);
    return n;
}

static ssize_t pressure(int fd, const void *buf, size_t n, int flags)
{
    const uint8_t *data = buf;
    assert(fd == FAKE_FD && flags == MSG_DONTWAIT && n >= 4);
    int group = !memcmp(data, "FVB1", 4);
    /* Reject the full group. Allow two fallback frames and reject the
     * remaining suffix until the ACK task has acquired the lwIP mutex. */
    if (!released && (group || delivered >= 2)) {
        errno = ENOBUFS;
        return -1;
    }
    if (group) {
        size_t pos = 4;
        while (pos < n) {
            assert(pos + 2 <= n);
            unsigned len = data[pos] * 256u + data[pos + 1];
            pos += 2;
            assert(pos + len <= n);
            capture_ip(data + pos, len);
            pos += len;
        }
    } else {
        capture_ip(data + 4, n - 4);
    }
    return n;
}

static void acknowledge(struct tcp_pcb *pcb)
{
    struct pbuf *p = pbuf_alloc(PBUF_RAW, IP_HLEN + TCP_HLEN, PBUF_RAM);
    assert(p);
    memset(p->payload, 0, p->tot_len);
    struct ip_hdr *ip = p->payload;
    IPH_VHL_SET(ip, 4, 5);
    IPH_LEN_SET(ip, htons(p->len));
    IPH_PROTO_SET(ip, IP_PROTO_TCP);
    IPH_TTL_SET(ip, 64);
    ip->src.addr = ip4_addr_get_u32(ip_2_ip4(&pcb->remote_ip));
    ip->dest.addr = ip4_addr_get_u32(ip_2_ip4(&pcb->local_ip));
    IPH_CHKSUM_SET(ip, inet_chksum(ip, IP_HLEN));
    assert(!pbuf_remove_header(p, IP_HLEN));
    struct tcp_hdr *ack = p->payload;
    TCPH_HDRLEN_FLAGS_SET(ack, 5, TCP_ACK);
    ack->src = htons(pcb->remote_port);
    ack->dest = htons(pcb->local_port);
    ack->seqno = htonl(pcb->rcv_nxt);
    ack->ackno = htonl(BASE + 2 * MSS);
    ack->wnd = htons(62000);
    ack->chksum = inet_chksum_pseudo(p, IP_PROTO_TCP, TCP_HLEN,
                                     ip_2_ip4(&pcb->remote_ip), ip_2_ip4(&pcb->local_ip));
    assert(!pbuf_add_header(p, IP_HLEN));
    assert(ip4_input(p, &netif) == ERR_OK);
    assert(pcb->lastack == BASE + 2 * MSS);
}

static void writer(void *unused)
{
    (void)unused;
    hev_task_mutex_lock(&mutex);
    assert(fv_tcp_output(&flow) == ERR_OK);
    assert(released && !batch.busy && !batch.count && !batch.active);
    assert(batch.waits && batch.recoveries == 1 && !batch.aborts && !batch.cancelled);
    hev_task_mutex_unlock(&mutex);
}

static void peer(void *unused)
{
    (void)unused;
    while (!batch.busy)
        hev_task_yield(HEV_TASK_YIELD);
    hev_task_mutex_lock(&mutex);
    struct tcp_pcb *pcb = flow.pcb;
    assert(!batch.active && batch.count == 2 && delivered == 2);
    assert(pcb->snd_nxt == BASE + 4 * MSS && !!pcb->unsent == !rto);
    acknowledge(pcb);
    if (rto) {
        /* Drive the actual slow timer to expiry, without waiting on wall time. */
        assert(pcb->unacked && pcb->rto > 0);
        pcb->rtime = pcb->rto - 1;
        tcp_slowtmr();
    }
    released = 1;
    hev_task_mutex_unlock(&mutex);
}

int main(int argc, char **argv)
{
    assert(argc == 2 && FV_COUNT == 4 && FV_MTU == 8000);
    rto = !strcmp(argv[1], "rto");
    limited = !strcmp(argv[1], "window");
    assert(rto || limited || !strcmp(argv[1], "ack"));
    assert(hev_task_system_init() == 0);
    assert(hev_task_mutex_init(&mutex) == 0);
    lwip_init();
    assert(netif_add_noaddr(&netif, NULL, netif_init_handler, ip_input));
    netif.mtu = FV_MTU;
    ip4_addr_t local, mask, gateway;
    IP4_ADDR(&local, 192, 0, 2, 1);
    IP4_ADDR(&mask, 255, 255, 255, 0);
    IP4_ADDR(&gateway, 0, 0, 0, 0);
    netif_set_addr(&netif, &local, &mask, &gateway);
    netif_set_up(&netif);
    netif_set_link_up(&netif);
    netif_set_default(&netif);
    run = batch.enabled = 1;
    tun_fd = FAKE_FD;
    flow.mutex = &mutex;
    hev_socks5_set_timeout(HEV_SOCKS5(&flow), 5000);
    struct tcp_pcb *pcb = flow.pcb = tcp_new_ip_type(IPADDR_TYPE_V4);
    assert(pcb);
    IP_ADDR4(&pcb->local_ip, 192, 0, 2, 1);
    IP_ADDR4(&pcb->remote_ip, 192, 0, 2, 2);
    pcb->local_port = 1234;
    pcb->remote_port = 5678;
    pcb->mss = MSS;
    pcb->cwnd = pcb->snd_wnd = pcb->snd_wnd_max = 62000;
    if (limited) pcb->cwnd = 4 * MSS;
    pcb->rcv_nxt = 101;
    pcb->snd_lbb = pcb->lastack = pcb->snd_nxt = BASE;
    pcb->state = ESTABLISHED;
    tcp_nagle_disable(pcb);
    TCP_REG_ACTIVE(pcb);
    for (unsigned i = 0; i < sizeof(payload); ++i) payload[i] = 1 + i / MSS;
    assert(tcp_write(pcb, payload, MSS * (rto ? 4 : 5), 0) == ERR_OK);
    HevTask *a = hev_task_new(86016), *b = hev_task_new(86016);
    assert(a && b);
    hev_task_run(a, writer, NULL);
    hev_task_run(b, peer, NULL);
    hev_task_system_run();
    printf("{\"event\":\"%s\",\"direct\":%u,\"nrtx\":%u,\"order\":[", argv[1], direct, pcb->nrtx);
    for (unsigned i = 0; i < delivered; ++i) printf("%s%u", i ? "," : "", order[i]);
    /* Withhold the next ACK. A deferred timeout must still retransmit genuine
     * unacknowledged data after the pending batch has reached the output. */
    if (rto && !pcb->nrtx) {
        assert(delivered == 4);
        tcp_slowtmr();
        assert(pcb->nrtx == 1 && delivered == 5 && order[4] == 3);
    }
    puts("]}");
    tcp_abandon(pcb, 0);
    netif_remove(&netif);
    hev_task_system_fini();
    return 0;
}
