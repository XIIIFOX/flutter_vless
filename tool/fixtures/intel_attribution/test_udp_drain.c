/* Appended to the offline udp-errno-test.c stubs by test_udp_drain.py. */
#ifdef MSG_WAITFORONE
#error "Expected Darwin recvmsg fallback"
#endif
static const char *input;
static char output[16];
static int connects;

int fake_connect (int fd, const struct sockaddr *peer, socklen_t len)
{
    assert (fd == 9912 && peer && len == sizeof (struct sockaddr_in6));
    ++connects;
    return 0;
}

ssize_t fake_recvmsg (int fd, struct msghdr *msg, int flags)
{
    unsigned char frame[] = {0, 0, 0, 1, 192, 0, 2, 42, 0xb2, 0x6e, 0xa5, 0};
    assert (fd == 9912 && flags == MSG_DONTWAIT);
    assert (msg->msg_iovlen == 1 && msg->msg_iov[0].iov_len == UDP_SOCKS5_RECV_BUF_SIZE);
    assert (!msg->msg_flags && reads < strlen (input));
    char c = input[reads++];
    if (c == '.') { errno = EAGAIN; return -1; }
    if (c == '^') { errno = EINTR; return -1; }
    if (c == '!') { errno = EBADF; return -1; }
    if (c == '*') msg->msg_flags |= MSG_TRUNC;
    frame[11] = c;
    memcpy (msg->msg_iov[0].iov_base, frame, sizeof (frame));
    return c == '?' ? 2 : sizeof (frame);
}

err_t udp_sendfrom (struct udp_pcb *pcb, struct pbuf *p, const ip_addr_t *src, u16_t port)
{
    assert (lock_held && port == 45678 && p == &packet && p->len == 2);
    assert (*(unsigned char *)p->payload == 0xa5);
    ++writes;
    if (mode == STUCK || mode == STOP || (mode == WOULD_BLOCK && writes == 1))
        return ERR_WOULDBLOCK;
    assert (delivered < sizeof (output) - 1);
    output[delivered++] = ((char *)p->payload)[1];
    return ERR_OK;
}

static void check (unsigned num, int associated, enum Mode m, const char *events,
                   int expected_reads, int status, const char *expected)
{
    HevObjectClass klass = { .iface = iface };
    HevSocks5SessionUDP session = { 0 };
    HEV_OBJECT (&session)->klass = &klass;
    active = HEV_SOCKS5 (&session);
    active->fd = 9911;
    active->timeout = 60000;
    active->type = HEV_SOCKS5_TYPE_UDP_IN_UDP;
    active->udp_associated = associated;
    mode = m;
    input = events;
    memset (output, 0, sizeof (output));
    reads = writes = delivered = sleeps = connects = 0;
    HevSocks5UDPMsg *msg = malloc (num * (sizeof (*msg) + UDP_SOCKS5_RECV_BUF_SIZE));
    assert (msg);
    int got = hev_socks5_session_udp_fwd_b (&session, msg, (char *)(msg + num), num);
    free (msg);
    assert (got == status && reads == expected_reads && !strcmp (output, expected));
    assert (!waits && !yields && !polls && !lock_held);
    assert (sleeps == (m == STUCK || m == STOP || m == WOULD_BLOCK));
    assert (connects == (!associated && *events == 'a'));
    assert (active->udp_associated == (associated || connects));
}

int main (void)
{
    check (1, 1, GOOD, "ab", 1, 1, "a");
    check (5, 1, GOOD, "abcdef", 5, 1, "abcde");
    check (10, 1, GOOD, "abcdefghijk", 10, 1, "abcdefghij");
    check (5, 1, GOOD, ".a", 1, 0, "");
    check (5, 1, GOOD, "a^b.c", 4, 1, "ab");
    check (5, 1, GOOD, "a*b.c", 4, 1, "ab");
    check (5, 1, GOOD, "*****a", 5, 1, "");
    check (5, 1, GOOD, "a!b", 2, -1, "a");
    check (5, 1, GOOD, "a?b", 2, -1, "a");
    check (5, 0, GOOD, "*a", 1, 1, "");
    check (5, 0, GOOD, "ab", 1, 1, "a");
    check (5, 1, WOULD_BLOCK, "ab", 1, 1, "a");
    check (5, 1, STUCK, "ab", 1, 1, "");
    check (5, 1, STOP, "ab", 1, -1, "");
    puts ("Darwin UDP drain: 14 offline cases passed");
    return 0;
}
