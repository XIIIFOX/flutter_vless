/* Privileged, read-only observation inside the disposable API 35 x86_64 AVD.
 * SOCK_DGRAM on tun0 starts at IPv4. The kernel filter copies only the first
 * 34 bytes of IPv4/TCP headers for 10.0.2.2:18083 (fixed 20-byte IPv4 header).
 * Output is monotonic time, direction, ephemeral-port identifier, flags and a handshake sequence key.
 */
#include <arpa/inet.h>
#include <errno.h>
#include <linux/filter.h>
#include <linux/if_ether.h>
#include <linux/if_packet.h>
#include <net/if.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

static int64_t millis(void) {
    struct timespec now;
    if (clock_gettime(CLOCK_BOOTTIME, &now)) exit(2);
    return (int64_t)now.tv_sec * 1000 + now.tv_nsec / 1000000;
}

int main(int argc, char **argv) {
    if (argc != 2 || getuid() != 0) return 2;
    const int64_t deadline = millis() + 420000;
    unsigned index;
    while (!(index = if_nametoindex("tun0"))) {
        if (millis() >= deadline || access(argv[1], F_OK) == 0) return 3;
        usleep(100000);
    }
    int fd = socket(AF_PACKET, SOCK_DGRAM, 0);
    if (fd < 0) { perror("packet socket"); return 4; }
    struct sock_filter ins[] = {
        /* ETH_P_ALL is required for dev_queue_xmit_nit to deliver outgoing SYNs.
         * Select ETH_P_IP in the kernel filter, before copying any header. */
        BPF_STMT(BPF_LD|BPF_W|BPF_ABS, SKF_AD_OFF + SKF_AD_PROTOCOL),
        BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K, ETH_P_IP, 0, 15),
        BPF_STMT(BPF_LD|BPF_B|BPF_ABS, 0),             /* 0 IPv4 without options */
        BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K, 0x45, 0, 13),
        BPF_STMT(BPF_LD|BPF_B|BPF_ABS, 9),             /* 2 TCP */
        BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K, IPPROTO_TCP, 0, 11),
        BPF_STMT(BPF_LD|BPF_W|BPF_ABS, 16),            /* 4 guest to origin */
        BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K, 0x0a000202, 0, 2),
        BPF_STMT(BPF_LD|BPF_H|BPF_ABS, 22),
        BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K, 18083, 4, 7),
        BPF_STMT(BPF_LD|BPF_W|BPF_ABS, 12),            /* 8 origin to guest */
        BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K, 0x0a000202, 0, 5),
        BPF_STMT(BPF_LD|BPF_H|BPF_ABS, 20),
        BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K, 18083, 0, 3),
        BPF_STMT(BPF_LD|BPF_B|BPF_ABS, 33),            /* 12 FIN/SYN/RST */
        BPF_JUMP(BPF_JMP|BPF_JSET|BPF_K, 0x07, 0, 1),
        BPF_STMT(BPF_RET|BPF_K, 34),
        BPF_STMT(BPF_RET|BPF_K, 0),
    };
    struct sock_fprog filter = {.len=sizeof(ins)/sizeof(ins[0]), .filter=ins};
    struct sockaddr_ll addr = {.sll_family=AF_PACKET, .sll_protocol=htons(ETH_P_ALL), .sll_ifindex=(int)index};
    if (setsockopt(fd, SOL_SOCKET, SO_ATTACH_FILTER, &filter, sizeof(filter)) ||
        bind(fd, (struct sockaddr *)&addr, sizeof(addr))) { perror("filter/bind"); return 5; }
    printf("ready %lld %u\n", (long long)millis(), index);
    fflush(stdout);
    struct pollfd poller={.fd=fd,.events=POLLIN};
    while (millis() < deadline && access(argv[1], F_OK) != 0) {
        if (poll(&poller, 1, 200) <= 0) continue;
        uint8_t bytes[34];
        ssize_t n=recv(fd,bytes,sizeof(bytes),MSG_DONTWAIT);
        if (n < 0 && (errno == EINTR || errno == EAGAIN)) continue;
        /* Instrumentation closes its VPN before the host's cleanup stop file.
         * Flush packet/drop statistics when tun0 disappears during that gap. */
        if (n < 0 && (errno == ENETDOWN || errno == ENODEV || errno == ENXIO)) break;
        if (n != (ssize_t)sizeof(bytes)) { perror("packet read"); return 6; }
        unsigned out=bytes[16]==10 && bytes[19]==2;
        unsigned p=out ? 20 : 22;
        unsigned port=(unsigned)bytes[p]*256 + bytes[p+1];
        unsigned at=out ? 24 : 28;
        uint32_t seq=((uint32_t)bytes[at]<<24) | ((uint32_t)bytes[at+1]<<16) |
                     ((uint32_t)bytes[at+2]<<8) | (uint32_t)bytes[at+3];
        printf("%lld %u %u %u %u\n",(long long)millis(),out,port,bytes[33],seq);
    }
    struct tpacket_stats stats;
    socklen_t len=sizeof(stats);
    if (getsockopt(fd,SOL_PACKET,PACKET_STATISTICS,&stats,&len)) return 7;
    printf("capture %u %u %lld\n",stats.tp_packets,stats.tp_drops,(long long)millis());
    close(fd);
    return 0;
}
