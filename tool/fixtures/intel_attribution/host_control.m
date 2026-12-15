// Standalone guest controls. No bridge, libXray, HEV, utun, or route changes.
// All times are seconds of uptime, the same time base as the Swift probe.
#import <Foundation/Foundation.h>
#include <CommonCrypto/CommonDigest.h>
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <mach/mach_time.h>
#include <poll.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#define CHECK(v) do { if (!(v)) { fprintf(stderr,"control failure at %d, errno %d\n", __LINE__, errno); _exit(2); } } while (0)
enum { BLOCK = 65536, RATE = 80, TICK_HZ = 100 };
static mach_timebase_info_data_t scale;
static double start;
static int tx, rx;
static _Atomic bool done;
static uint64_t sent, received;
static double max_gap;
static uint8_t input[512 * 1024];

static double now(void) {
    return (double)mach_absolute_time() * scale.numer / scale.denom * 1e-9;
}

static void until(double when) {
    uint64_t t = (uint64_t)(when * 1e9 * scale.denom / scale.numer);
    while (mach_absolute_time() < t) {
        kern_return_t rc = mach_wait_until(t);
        CHECK(rc == KERN_SUCCESS || rc == KERN_ABORTED);
    }
}

// No networking or hashing on this thread. Record every missed 40 ms interval.
static void *ticker(void *arg) {
    (void)arg;
    double prev = now(), due = prev, worst = 0, last = prev;
    unsigned n = 0;
    while (!atomic_load(&done)) {
        due += 1.0 / TICK_HZ;
        until(due);
        double t = now();
        if (t-prev > .04)
            printf("{\"kind\":\"late_tick\",\"from\":%.9f,\"due\":%.9f,\"to\":%.9f}\n", prev,due,t);
        if (t-prev > worst) worst = t-prev;
        if (t > due+.01) due = t;
        n++;
        if (t-last >= 1) {
            printf("{\"kind\":\"ticks\",\"from\":%.9f,\"to\":%.9f,\"n\":%u,\"max_s\":%.9f}\n",last,t,n,worst);
            last=t; n=0; worst=0;
        }
        prev=t;
    }
    return NULL;
}

// Fixed independent kernel and user work, every 250 ms. Only thread CPU is timed.
static void *cost(void *arg) {
    (void)arg;
    int pair[2];
    CHECK(socketpair(AF_UNIX, SOCK_DGRAM, 0, pair) == 0);
    uint8_t expected[CC_SHA256_DIGEST_LENGTH], digest[CC_SHA256_DIGEST_LENGTH], packet[128]={1}, buf[128];
    CC_SHA256(input, sizeof input, expected);
    double due = start;
    while (!atomic_load(&done)) {
        until(due);
        double t = now();
        uint64_t a=clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID);
        for (unsigned i=0; i<256; i++) {
            CHECK(send(pair[0],packet,sizeof packet,MSG_DONTWAIT) == sizeof packet);
            CHECK(recv(pair[1],buf,sizeof buf,MSG_DONTWAIT) == sizeof buf);
            CHECK(!memcmp(packet,buf,sizeof packet));
        }
        uint64_t b=clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID);
        CC_SHA256(input, sizeof input, digest);
        uint64_t c=clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID);
        CHECK(!memcmp(expected,digest,sizeof digest));
        double end=now();
        printf("{\"kind\":\"work\",\"from\":%.9f,\"to\":%.9f,\"socket_us\":%.3f,\"hash_us\":%.3f}\n",t,end,(b-a)/1e3,(c-b)/1e3);
        due += .25;
        if (due < end) due = end+.25;
    }
    close(pair[0]); close(pair[1]);
    return NULL;
}

static void ready(int fd, short events) {
    struct pollfd p = {.fd=fd, .events=events};
    CHECK(poll(&p,1,2000)==1 && (p.revents & events));
}

// New loopback connection and one-byte round trip, independent of the bulk
// stream. Both endpoints live on this thread. Bound all waits during shutdown.
static void *handshake(void *arg) {
    (void)arg;
    struct sockaddr_in addr={.sin_len=sizeof addr,.sin_family=AF_INET,.sin_addr.s_addr=htonl(INADDR_LOOPBACK)};
    socklen_t len=sizeof addr;
    int listener=socket(AF_INET,SOCK_STREAM,0);
    CHECK(listener>=0 && fcntl(listener,F_SETFL,O_NONBLOCK)==0);
    CHECK(bind(listener,(struct sockaddr*)&addr,len)==0 && getsockname(listener,(struct sockaddr*)&addr,&len)==0);
    CHECK(listen(listener,1)==0);
    double due=start;
    while (!atomic_load(&done)) {
        double t=now();
        if (t<due) { until(due-t>.1 ? t+.1 : due); continue; }
        int client=socket(AF_INET,SOCK_STREAM,0);
        CHECK(client>=0 && fcntl(client,F_SETFL,O_NONBLOCK)==0);
        double begin=now();
        if (connect(client,(struct sockaddr*)&addr,sizeof addr)!=0) {
            CHECK(errno==EINPROGRESS);
            ready(client,POLLOUT);
            int error;
            socklen_t size=sizeof error;
            CHECK(getsockopt(client,SOL_SOCKET,SO_ERROR,&error,&size)==0 && !error);
        }
        double connected=now();
        ready(listener,POLLIN);
        struct sockaddr_in peer, local;
        int server=accept(listener,(struct sockaddr*)&peer,&len);
        double accepted=now();
        CHECK(server>=0 && getsockname(client,(struct sockaddr*)&local,&len)==0);
        CHECK(peer.sin_port==local.sin_port && peer.sin_addr.s_addr==addr.sin_addr.s_addr);
        char byte;
        CHECK(send(client,"x",1,MSG_DONTWAIT)==1);
        ready(server,POLLIN);
        CHECK(recv(server,&byte,1,MSG_DONTWAIT)==1 && byte=='x');
        double receivedAt=now();
        CHECK(send(server,&byte,1,MSG_DONTWAIT)==1);
        ready(client,POLLIN);
        CHECK(recv(client,&byte,1,MSG_DONTWAIT)==1 && byte=='x');
        double end=now();
        close(server); close(client);
        printf("{\"kind\":\"handshake\",\"due\":%.9f,\"from\":%.9f,\"connected\":%.9f,"
               "\"accepted\":%.9f,\"received\":%.9f,\"to\":%.9f}\n",due,begin,connected,accepted,receivedAt,end);
        due+=1;
        if (due<end) due=end+1;
    }
    close(listener);
    return NULL;
}

struct Header { uint64_t index; double previous, planned, sleeping, generated; };

static void *sender(void *arg) {
    (void)arg;
    uint8_t block[BLOCK];
    memset(block,0x6b,sizeof block);
    double prev=start;
    while (!atomic_load(&done)) {
        @autoreleasepool {
            double planned=start+(double)sent/RATE, before=now();
            if (planned > before) [NSThread sleepForTimeInterval:planned-before];
            struct Header h={sent,prev,planned,before,now()};
            memcpy(block,&h,sizeof h);
            for (size_t pos=0;pos<BLOCK;) {
                ssize_t n=send(tx,block+pos,BLOCK-pos,0);
                if (n<0 && errno==EINTR) continue;
                CHECK(n>0);
                pos+=(size_t)n;
            }
            prev=now();
            if (prev-h.generated > .04)
                printf("{\"kind\":\"send\",\"index\":%llu,\"from\":%.9f,\"to\":%.9f}\n",sent,h.generated,prev);
            sent++;
        }
    }
    CHECK(shutdown(tx,SHUT_WR)==0);
    return NULL;
}

static void *receiver(void *arg) {
    (void)arg;
    uint8_t buf[BLOCK], expected[BLOCK];
    memset(expected,0x6b,sizeof expected);
    double prev=start, last=start, worst=0;
    for (;;) {
        size_t pos=0;
        while (pos<BLOCK) {
            ssize_t n=recv(rx,buf+pos,BLOCK-pos,0);
            if (n<0 && errno==EINTR) continue;
            CHECK(n>=0);
            if (!n) { CHECK(!pos); return NULL; }
            pos+=(size_t)n;
        }
        struct Header h;
        memcpy(&h,buf,sizeof h);
        CHECK(h.index==received && !memcmp(buf+sizeof h,expected+sizeof h,BLOCK-sizeof h));
        double t=now(), gap=t-prev;
        if (gap>worst) worst=gap;
        if (gap>max_gap) max_gap=gap;
        if (gap>=.04)
            printf("{\"kind\":\"direct_gap\",\"index\":%llu,\"from\":%.9f,\"to\":%.9f,\"prev_send\":%.9f,\"due\":%.9f,\"sleep\":%.9f,\"generated\":%.9f}\n",h.index,prev,t,h.previous,h.planned,h.sleeping,h.generated);
        received++;
        if (received%RATE==0) {
            printf("{\"kind\":\"direct\",\"from\":%.9f,\"to\":%.9f,\"blocks\":%llu,\"max_s\":%.9f}\n",last,t,received,worst);
            last=t; worst=0;
        }
        prev=t;
    }
}

int main(void) {
    @autoreleasepool {
        CHECK(getenv("GITHUB_ACTIONS") && !strcmp(getenv("GITHUB_ACTIONS"),"true"));
        CHECK(getenv("RUNNER_ENVIRONMENT") && !strcmp(getenv("RUNNER_ENVIRONMENT"),"github-hosted"));
        CHECK(getenv("GITHUB_JOB") && (!strcmp(getenv("GITHUB_JOB"),"macos-released-default") ||
                                      !strcmp(getenv("GITHUB_JOB"),"intel-direct-baseline")));
        CHECK(geteuid()!=0);
        CHECK(mach_timebase_info(&scale)==KERN_SUCCESS);
        setvbuf(stdout,NULL,_IOLBF,0);
#if FV_SPIKE
        // Independent, low duty cycle. Avoid adding another bulk stream.
        void *(*workers[])(void*)={ticker,cost};
#else
        int listener=socket(AF_INET,SOCK_STREAM,0);
        struct sockaddr_in addr={.sin_len=sizeof addr,.sin_family=AF_INET,.sin_addr.s_addr=htonl(INADDR_LOOPBACK)};
        socklen_t sz=sizeof addr;
        CHECK(bind(listener,(struct sockaddr*)&addr,sz)==0 && getsockname(listener,(struct sockaddr*)&addr,&sz)==0);
        CHECK(listen(listener,1)==0);
        tx=socket(AF_INET,SOCK_STREAM,0);
        CHECK(connect(tx,(struct sockaddr*)&addr,sz)==0);
        rx=accept(listener,NULL,NULL);
        CHECK(rx>=0);
        close(listener);
        void *(*workers[])(void*)={ticker,cost,receiver,sender,handshake};
#endif
        enum { workersCount=sizeof workers/sizeof workers[0] };
        pthread_t threads[workersCount];
        start=now();
        double swiftClock=NSProcessInfo.processInfo.systemUptime;
        printf("{\"kind\":\"start\",\"t\":%.9f,\"swift\":%.9f}\n",start,swiftClock);
        for (int i=0;i<workersCount;i++) CHECK(!pthread_create(&threads[i],NULL,workers[i],NULL));
        // The parent owns the writing end. EOF also stops the process on parent exit.
        while (getchar()!=EOF) {}
        atomic_store(&done,true);
        for (int i=0;i<workersCount;i++) CHECK(!pthread_join(threads[i],NULL));
#if !FV_SPIKE
        close(tx); close(rx);
#endif
        struct rusage r;
        CHECK(!getrusage(RUSAGE_SELF,&r));
#if !FV_SPIKE
        CHECK(received==sent && sent>0);
#endif
        printf("{\"kind\":\"stop\",\"t\":%.9f,\"blocks\":%llu,\"peak_gap\":%.9f,\"cpu_s\":%.6f}\n",
               now(),received,max_gap,r.ru_utime.tv_sec+r.ru_stime.tv_sec+(r.ru_utime.tv_usec+r.ru_stime.tv_usec)/1e6);
        return 0;
    }
}
