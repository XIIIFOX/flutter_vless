"""Test the prepared ACK ledger on synthetic headers. No sockets, traffic or routes."""
import subprocess
import sys
import tempfile
from pathlib import Path


TEST = r'''
#include <assert.h>
#include <stdint.h>
#include <string.h>

struct pbuf { void *payload; uint16_t len, tot_len; };
static size_t pbuf_copy_partial(const struct pbuf *p, void *dst, size_t bytes, size_t offset) {
    if (offset+bytes > p->tot_len) return 0;
    memcpy(dst, (const uint8_t *)p->payload+offset, bytes);
    return bytes;
}
struct tcp_pcb {
    uint32_t lastack, cwnd, snd_wnd;
    void *unsent, *unacked;
    int rtime, rto, persist_backoff;
};

#include "fv-stage.h"
#include "fv-ack-hooks.h"

static void put(uint8_t *p, uint32_t v) {
    p[0] = v>>24; p[1] = v>>16; p[2] = v>>8; p[3] = v;
}

int main(void) {
    uint8_t frame[44]={0}, data[56]={0};
    uint8_t *up=frame+4;
    up[0]=data[0]=0x45;
    up[9]=data[9]=6;
    up[3]=40; data[3]=56;
    put(up+12,0x0a005502); put(data+16,0x0a005502);
    put(up+16,0xc0000201); put(data+12,0xc0000201);
    put(up+20,0x80740050); put(data+20,0x00508074);
    up[32]=data[32]=0x50;
    struct pbuf down={data,20,56}, ack={up,40,40};
    struct tcp_pcb pcb={.snd_wnd=8192,.cwnd=4096,.rto=3,.rtime=-1};
    uint64_t v[25]={0};
    for (int phase=0; phase<2; ++phase) {
        up[33]=2;
        fv_ack_bridge(frame,sizeof frame,1);
        fv_ack_input(&ack);
        uint32_t seq=UINT32_MAX-7;
        fv_ack_begin(seq);
        fv_start();
        assert(!fv_ack_for_byte(0,v));
        uint64_t offset=UINT64_C(4)<<32;
        fv_tx_bytes=offset;
        fv_now.offset=fv_now.acknowledged=offset;
        fv_now.end=offset+16;
        put(data+24,seq);
        fv_ack_tx(&down);
        fv_record(0);
        assert(fv_ack_for_byte(offset,v) && !v[4] && v[0]==offset && v[1]==offset+16);
        assert(!fv_ack_for_byte(0,v));
        fv_ack_full(&pcb,16,16);
        up[33]=16;
        pcb.lastack=seq+16;
        put(up+28,pcb.lastack);
        uint64_t sent=fv_clock();
        fv_ack_input(&ack);
        fv_ack_release(&pcb,16,16);
        fv_now.acknowledged+=16;
        fv_now.end+=16;
        put(data+24,seq+16);
        fv_ack_tx(&down);
        fv_record(0);
        // The consumer can receive before send() returns. No fabricated stamp.
        assert(fv_ack_for_byte(offset+16,v) && !v[8]);
        fv_ack_bridge(frame,sizeof frame,sent);
        fv_ack_bridge(frame,sizeof frame,sent+1); // same ACK number, different ordinal
        assert(fv_ack_for_byte(offset+31,v) && v[2]==8 && v[7]==8 && v[8]==sent);
        assert(v[4]<=v[8] && v[8]<=v[9] && v[9]<=v[10] && v[10]<=v[3]);
        assert(v[5]==offset && v[6]==offset+16 && v[18]==16 && v[19]==16 && v[20]==16);
        assert(v[11]==8192 && v[12]==4096 && v[15]==3 && v[16]==0);
        assert(!fv_ack_for_byte(offset+32,v));
        fv_ack_tx(&down); // a retransmit invalidates the monotonic map
        assert(!fv_ack_for_byte(offset+16,v));
        fv_finish();
    }
}
'''


def main(root):
    with tempfile.TemporaryDirectory(dir=root.parent) as path:
        binary = Path(path)/'ack-test'
        subprocess.run(['xcrun','clang','-O2','-Wall','-Wextra','-Werror','-I',str(root/'src'),
                        '-x','c','-','-o',str(binary)], input=TEST,text=True,check=True)
        subprocess.run([str(binary)],check=True,timeout=10)
    print('PASS ACK ledger, full ring, late bridge completion, duplicate ACK, wrap, retransmit and reconnect')


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve())
