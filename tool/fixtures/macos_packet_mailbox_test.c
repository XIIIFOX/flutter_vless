#include "fv-packet-mailbox.h"

#include <assert.h>
#include <dispatch/dispatch.h>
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

static void
signal_pending(void *context)
{
    dispatch_semaphore_signal(context);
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
    assert(fv_packet_mailbox_token_reads(mailbox) == fv_packet_mailbox_notifies(mailbox));
    fv_packet_mailbox_destroy(mailbox);

    mailbox = fv_packet_mailbox_create(pair[0], pair[1], 4004);
    assert(mailbox);
    dispatch_semaphore_t pending = dispatch_semaphore_create(0);
    assert(pending);
    fv_packet_mailbox_set_notify(mailbox, signal_pending, pending);
    assert(pthread_create(&producer, NULL, publish_in_order, mailbox) == 0);
    for (uint32_t count = 0; count < messages; count++) {
        uint32_t first, second;
        while (fv_packet_mailbox_receive_split(mailbox, &first, sizeof(first), &second, sizeof(second)) < 0) {
            assert(errno == EAGAIN);
            assert(dispatch_semaphore_wait(pending, dispatch_time(DISPATCH_TIME_NOW, 2 * NSEC_PER_SEC)) == 0);
        }
        assert(first == count && second == ~count);
    }
    assert(pthread_join(producer, NULL) == 0 && !ready(pair[1], 0));
    assert(fv_packet_mailbox_notifies(mailbox) > 0);
    assert(fv_packet_mailbox_token_reads(mailbox) == 0);
    assert(fv_packet_mailbox_send(mailbox, &value, sizeof(value)) == sizeof(value));
    assert(fv_packet_mailbox_clear(mailbox) == 0 && !ready(pair[1], 0));
    assert(fv_packet_mailbox_receive(mailbox, &value, sizeof(value)) == -1 && errno == EAGAIN);
    fv_packet_mailbox_destroy(mailbox);
    dispatch_release(pending);
    close(pair[0]);
    close(pair[1]);
    printf("PASS bounded mailbox, FIFO, exact split frames, 100000 concurrent items per mode, no lost wake\n");
}
