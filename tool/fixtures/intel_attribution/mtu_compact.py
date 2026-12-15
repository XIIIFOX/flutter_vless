"""Right-size short datagrams only in a backed-up experimental HEV queue."""
from pathlib import Path
import sys

from instrument import replace


ANCHOR = 'static void\nudp_recv_handler (void *arg, struct udp_pcb *pcb, struct pbuf *p,'
ORIGINAL = '    frame->data = p;'
CANDIDATE = '''    frame->data = self->frames >= 5 ? fv_compact_udp_packet (p) : p;'''

# PBUF_RAM is allocated for the full input MTU. Merely shrinking len/tot_len
# cannot return the backing allocation to this build's custom allocator.
HELPER = '''static struct pbuf *
fv_compact_udp_packet (struct pbuf *p)
{
    /* The r2 sender reads one contiguous payload. Leave other ownership and
     * layout cases alone, including any packet held by another consumer. */
    if (!p->tot_len || p->tot_len > 4000 || p->len != p->tot_len ||
        p->next || p->ref != 1 || (p->flags & PBUF_FLAG_IS_CUSTOM) ||
        !pbuf_match_allocsrc (p, PBUF_TYPE_ALLOC_SRC_MASK_STD_HEAP))
        return p;

    int saved_errno = errno;
    fv_count (&fv.compact_attempts);
    struct pbuf *small = pbuf_alloc (PBUF_RAW, p->tot_len, PBUF_RAM);
    if (small) {
        if (pbuf_copy (small, p) == ERR_OK) {
            small->flags = p->flags;
            small->if_idx = p->if_idx;
            pbuf_free (p);
            p = small;
            fv_count (&fv.compacted);
        } else {
            pbuf_free (small);
        }
    }
    errno = saved_errno;
    return p;
}

'''


def prepare(root):
    src = root / 'src'
    path = src / 'hev-socks5-session-udp.c'
    udp = path.read_text()
    if ('return UDP_SOCKS5_RECV_BUF_SIZE >= 8234 ? 8000 : 0;' not in (src/'hev-main.c').read_text()
            or 'fv_frame (frame, self->frames, &fv.enqueued);' not in udp
            or 'fv_compact_udp_packet' in udp):
        raise ValueError('Expected the instrumented MTU 8000 experiment before compaction')
    udp = replace(udp, ANCHOR, HELPER + ANCHOR)
    path.write_text(replace(udp, ORIGINAL, CANDIDATE))


if __name__ == '__main__':
    prepare(Path(sys.argv[1]))
