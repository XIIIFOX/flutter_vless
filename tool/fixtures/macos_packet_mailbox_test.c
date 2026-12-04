#include "fv-packet-mailbox.h"

#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

enum { capacity = 128, messages = 100000 };

static int
ready(int fd, int timeout_ms)
{
    struct pollfd item = { .fd = fd, .events = POLLIN };
    int status;
    do { status = poll(&item, 1, timeout_ms); } while (status < 0 && errno == EINTR);
    assert(status >= 0);
    return status && (item.revents & POLLIN);
}

static void *
publish_in_order(void *argument)
{
    FvPacketMailbox *mailbox = argument;
    for (uint32_t count = 0; count < messages; count++) {
        uint32_t data[] = { count, ~count };
        ssize_t status;
        while ((status = fv_packet_mailbox_send(mailbox, data, sizeof(data))) < 0) {
            assert(errno == EAGAIN);
            sched_yield();
        }
        assert(status == sizeof(data));
    }
    return NULL;
}

int
main(void)
{
    int pair[2];
    assert(socketpair(AF_UNIX, SOCK_DGRAM, 0, pair) == 0);
    for (int i = 0; i < 2; i++)
        assert(fcntl(pair[i], F_SETFL, O_NONBLOCK) == 0);
    FvPacketMailbox *mailbox = fv_packet_mailbox_create(pair[0], pair[1], 4004);
    assert(mailbox);
    assert(!ready(pair[1], 0));
    for (uint32_t count = 0; count < capacity; count++)
        assert(fv_packet_mailbox_send(mailbox, &count, sizeof(count)) == sizeof(count));
    uint32_t value = UINT32_MAX;
    assert(fv_packet_mailbox_send(mailbox, &value, sizeof(value)) == -1 && errno == EAGAIN);
    assert(fv_packet_mailbox_receive(mailbox, &value, sizeof(value) - 1) == -1 && errno == EMSGSIZE);
    assert(fv_packet_mailbox_notifies(mailbox) == 1);
    for (uint32_t count = 0; count < capacity; count++) {
        assert(ready(pair[1], 0));
        assert(fv_packet_mailbox_receive(mailbox, &value, sizeof(value)) == sizeof(value));
        assert(value == count);
    }
    assert(!ready(pair[1], 0));
    assert(fv_packet_mailbox_receive(mailbox, &value, sizeof(value)) == -1 && errno == EAGAIN);
    assert(fv_packet_mailbox_send(mailbox, &value, sizeof(value)) == sizeof(value));
    assert(fv_packet_mailbox_clear(mailbox) == 0 && !ready(pair[1], 0));

    pthread_t producer;
    assert(pthread_create(&producer, NULL, publish_in_order, mailbox) == 0);
    for (uint32_t count = 0; count < messages; count++) {
        uint32_t first, second;
        assert(ready(pair[1], 2000));
        assert(fv_packet_mailbox_receive_split(mailbox, &first, sizeof(first), &second, sizeof(second)) == 8);
        assert(first == count && second == ~count);
    }
    assert(pthread_join(producer, NULL) == 0 && !ready(pair[1], 0));
    fv_packet_mailbox_destroy(mailbox);
    close(pair[0]);
    close(pair[1]);
    printf("PASS bounded mailbox, FIFO, exact split frames, 100000 concurrent items, no lost wake\n");
}
