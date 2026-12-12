/* In-process lwIP and HEV tasks only. No tunnel init/worker, host interface,
 * route or network sockets. The direct path writes to an AF_UNIX socketpair.
 * Include the implementation to exercise its private retry/cancellation path. */
#include <sys/socket.h>
#include <unistd.h>
static ssize_t congested_send (int, const void *, size_t, int);
#define FV_BATCH_SEND congested_send
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wsign-compare"
#pragma clang diagnostic ignored "-Wunused-parameter"
#include "hev-socks5-tunnel.c"
#pragma clang diagnostic pop
#include <lwip/init.h>

enum scenario { RESUME, CANCEL, RESET, TIMEOUT };
static enum scenario mode;
static HevSocks5SessionTCP first, second;
static int socket_fds[2];
static int other_finished;
static unsigned attempts, sent;

static ssize_t
congested_send (int fd, const void *buf, size_t length, int flags)
{
    assert (fd == socket_fds[0] && flags == MSG_DONTWAIT);
    assert (batch.busy);
    attempts++;
    if (mode != RESUME || !other_finished || attempts <= 6) {
        errno = EAGAIN;
        return -1;
    }
    assert (length == 4 + 2 * (2 + 1040) && !memcmp (buf, "FVB1", 4));
    ++sent;
    return length;
}

static void
clear_pcb (void *arg, err_t err)
{
    (void)err;
    ((HevSocks5SessionTCP *)arg)->pcb = NULL;
}

static void
setup (HevSocks5SessionTCP *session, unsigned port)
{
    memset (session, 0, sizeof (*session));
    session->mutex = &mutex;
    hev_socks5_set_timeout (HEV_SOCKS5 (session), mode == TIMEOUT && session == &first ? 50 : 5000);
    struct tcp_pcb *pcb = tcp_new_ip_type (IPADDR_TYPE_V4);
    assert (pcb);
    session->pcb = pcb;
    IP_ADDR4 (&pcb->local_ip, 192, 0, 2, 1);
    IP_ADDR4 (&pcb->remote_ip, 192, 0, 2, 2);
    pcb->local_port = port;
    pcb->remote_port = 5678;
    pcb->mss = 1000;
    pcb->cwnd = pcb->snd_wnd = pcb->snd_wnd_max = 32000;
    pcb->snd_lbb = pcb->lastack = pcb->snd_nxt = 100;
    pcb->state = ESTABLISHED;
    tcp_nagle_disable (pcb);
    tcp_arg (pcb, session);
    tcp_err (pcb, clear_pcb);
    TCP_REG_ACTIVE (pcb);
    uint8_t payload[2000];
    memset (payload, port == 1234 ? 0x33 : 0x44, sizeof (payload));
    assert (tcp_write (pcb, payload, port == 1234 ? 2000 : 1000, TCP_WRITE_FLAG_COPY) == ERR_OK);
}

static void
sender (void *unused)
{
    (void)unused;
    hev_task_mutex_lock (&mutex);
    err_t result = fv_tcp_output (&first);
    assert (other_finished);
    assert (!batch.busy && !batch.active && !batch.count && !batch.used && !batch.direct_tcp);
    if (mode == RESUME) {
        assert (result == ERR_OK && batch.recoveries == 1 && !batch.aborts && sent == 1);
        assert (batch.packets == 2 && batch.groups == 1 && batch.waits >= 3);
    } else {
        assert (result == ERR_ABRT && !sent && !batch.packets);
        if (mode == TIMEOUT)
            assert (batch.aborts == 1 && !first.pcb);
        else
            assert (batch.cancelled == 1 && !batch.aborts);
    }
    hev_task_mutex_unlock (&mutex);
}

static void
other (void *unused)
{
    (void)unused;
    while (!batch.busy)
        hev_task_yield (HEV_TASK_YIELD);
    hev_task_mutex_lock (&mutex);
    assert (!batch.active && batch.count == 2);
    assert (fv_tcp_output (&second) == ERR_OK);
    uint8_t frame[1044];
    assert (recv (socket_fds[1], frame, sizeof (frame), MSG_DONTWAIT) == sizeof (frame));
    for (unsigned i = 44; i < sizeof (frame); ++i)
        assert (frame[i] == 0x44);
    if (mode == CANCEL)
        hev_socks5_set_timeout (HEV_SOCKS5 (&first), 0);
    if (mode == RESET)
        tcp_abandon (first.pcb, 0);
    other_finished = 1;
    hev_task_mutex_unlock (&mutex);
}

static void
exercise (enum scenario scenario)
{
    mode = scenario;
    attempts = sent = other_finished = 0;
    memset (&batch, 0, sizeof (batch));
    batch.enabled = run = 1;
    assert (socketpair (AF_UNIX, SOCK_DGRAM, 0, socket_fds) == 0);
    tun_fd = socket_fds[0];
    setup (&first, 1234);
    setup (&second, 1235);
    HevTask *a = hev_task_new (86016), *b = hev_task_new (86016);
    assert (a && b);
    hev_task_run (a, sender, NULL);
    hev_task_run (b, other, NULL);
    hev_task_system_run ();
    if (first.pcb)
        tcp_abandon (first.pcb, 0);
    if (second.pcb)
        tcp_abandon (second.pcb, 0);
    close (socket_fds[0]);
    close (socket_fds[1]);
    tun_fd = -1;
    run = 0;
}

int
main (void)
{
    assert (hev_task_system_init () == 0);
    assert (hev_task_mutex_init (&mutex) == 0);
    lwip_init ();
    assert (netif_add_noaddr (&netif, NULL, netif_init_handler, ip_input));
    netif.mtu = 1500;
    ip4_addr_t address, mask, gateway;
    IP4_ADDR (&address, 192, 0, 2, 1);
    IP4_ADDR (&mask, 255, 255, 255, 0);
    IP4_ADDR (&gateway, 0, 0, 0, 0);
    netif_set_addr (&netif, &address, &mask, &gateway);
    netif_set_up (&netif);
    netif_set_link_up (&netif);
    netif_set_default (&netif);
    exercise (RESUME);
    exercise (CANCEL);
    exercise (RESET);
    exercise (TIMEOUT);
    netif_remove (&netif);
    hev_task_system_fini ();
    puts ("PASS actual HEV scheduler: mutex released during retry, second stream, resume, cancel, reset, timeout");
    return 0;
}
