// Single IPv4 TCP download in the hosted Intel probe. Included after fv-stage.h.
// The HEV worker owns the pending state. Swift only reads published spans or
// publishes its successful ACK sends under fv_lock. No packet bodies retained.
#define FV_ACK_HISTORY (2 * FV_COUNT)
struct fv_tcp_meta {
    uint32_t seq, ack;
    uint16_t len, port;
    uint8_t flags;
};

static uint32_t fv_u32(const uint8_t *v) {
    return (uint32_t)v[0]<<24 | (uint32_t)v[1]<<16 | (uint32_t)v[2]<<8 | v[3];
}

// These fixtures use IPv4 without options at the IP layer. TCP options are OK.
static int fv_meta(const uint8_t *ip, size_t n, int up, struct fv_tcp_meta *m) {
    if (n < 40 || ip[0] != 0x45 || ip[9] != 6 || (ip[6]&0x3f) || ip[7]) return 0;
    if (fv_u32(ip+(up ? 12 : 16)) != 0x0a005502 ||
        fv_u32(ip+(up ? 16 : 12)) != 0xc0000201) return 0;
    unsigned t = up ? 22 : 20, local = up ? 20 : 22;
    unsigned header = 20 + 4*(ip[32]>>4);
    if (header < 40 || header > n || n != (size_t)(256*ip[2]+ip[3]) ||
        ip[t] || ip[t+1] != 80) return 0;
    m->port = (uint16_t)(256*ip[local]+ip[local+1]);
    m->seq = fv_u32(ip+24);
    m->ack = fv_u32(ip+28);
    m->flags = ip[33];
    m->len = (uint16_t)(n-header);
    return 1;
}

static int fv_packet(const struct pbuf *p, int up, struct fv_tcp_meta *m) {
    uint8_t h[40];
    if (p->len >= sizeof h) return fv_meta(p->payload, p->tot_len, up, m);
    return pbuf_copy_partial(p,h,sizeof h,0) == sizeof h && fv_meta(h,p->tot_len,up,m);
}

struct fv_sent_ack {
    uint64_t ordinal, time;
    uint32_t ack, seq;
    uint16_t port;
};
struct fv_tx {
    uint64_t start, end, time;
    uint32_t seq;
};
struct fv_release {
    uint64_t full, start, end, input, callback, ordinal;
    uint32_t ack, seq, port, wnd, cwnd, unsent, unacked, rto, rtime_plus_one, persist;
    uint32_t used, capacity, first_free, full_wnd, full_cwnd, full_unsent, full_unacked;
};
static struct fv_tx fv_tx_history[FV_ACK_HISTORY];
static struct fv_sent_ack fv_bridge_history[FV_ACK_HISTORY], fv_current_input;
static struct fv_release fv_release_history[FV_COUNT], fv_pending_release;
static uint64_t fv_bridge_id, fv_input_id, fv_tx_count, fv_tx_bytes;
static uint32_t fv_base_seq;
static int fv_tx_failed;

// Record a pre-send timestamp only after a complete successful datagram.
// The per-direction ordinal survives sequence wrap and disambiguates duplicate
// ACKs. A new SYN resets both independent counters after reconnect.
void fv_ack_bridge(const void *frame, size_t size, uint64_t started) {
    struct fv_tcp_meta m;
    if (size < 4 || !fv_meta((const uint8_t *)frame+4,size-4,1,&m)) return;
    if (m.flags & 2) {
        pthread_mutex_lock(&fv_lock);
        fv_bridge_id = 0;
        memset(fv_bridge_history,0,sizeof fv_bridge_history);
        pthread_mutex_unlock(&fv_lock);
    }
    if (!(m.flags & 16)) return;
    pthread_mutex_lock(&fv_lock);
    uint64_t id = ++fv_bridge_id;
    fv_bridge_history[id%FV_ACK_HISTORY] = (struct fv_sent_ack){id,started,m.ack,m.seq,m.port};
    pthread_mutex_unlock(&fv_lock);
}

void fv_ack_input(const struct pbuf *p) {
    uint64_t now = fv_clock();
    struct fv_tcp_meta m;
    fv_current_input = (struct fv_sent_ack){0};
    if (!fv_packet(p,1,&m)) return;
    if (m.flags & 2) fv_input_id = 0;
    if (m.flags & 16)
        fv_current_input = (struct fv_sent_ack){++fv_input_id,now,m.ack,m.seq,m.port};
}

static void fv_ack_begin(uint32_t base_seq) {
    pthread_mutex_lock(&fv_lock);
    fv_tx_count = fv_tx_bytes = 0;
    fv_tx_failed = 0;
    fv_base_seq = base_seq;
    fv_pending_release = (struct fv_release){0};
    pthread_mutex_unlock(&fv_lock);
}

// A successful lwIP tcp_output can leave the next segment queued. Map bytes
// only at the actual successful write to this worker's ordinary socketpair.
void fv_ack_tx(const struct pbuf *p) {
    uint64_t now = fv_clock();
    struct fv_tcp_meta m;
    if (!fv_packet(p,0,&m) || !m.len) return;
    pthread_mutex_lock(&fv_lock);
    if (m.seq != fv_base_seq+(uint32_t)fv_tx_bytes) fv_tx_failed = 1;
    if (!fv_tx_failed) {
        struct fv_tx tx = {fv_tx_bytes,fv_tx_bytes+m.len,now,m.seq};
        fv_tx_history[fv_tx_count++%FV_ACK_HISTORY] = tx;
        fv_tx_bytes = tx.end;
    }
    pthread_mutex_unlock(&fv_lock);
}

static void fv_ack_full(struct tcp_pcb *pcb, size_t used, size_t capacity) {
    if (!pcb || used != capacity || fv_pending_release.full) return;
    fv_pending_release = (struct fv_release){
        .full=fv_clock(), .capacity=(uint32_t)capacity,
        .full_wnd=pcb->snd_wnd, .full_cwnd=pcb->cwnd,
        .full_unsent=pcb->unsent != NULL, .full_unacked=pcb->unacked != NULL
    };
}

static void fv_ack_release(struct tcp_pcb *pcb, size_t used, uint32_t n) {
    struct fv_release *r = &fv_pending_release;
    if (!r->full || r->callback || !n || used != r->capacity) return;
    r->callback = fv_clock();
    r->start = fv_now.acknowledged;
    r->end = r->start+n;
    r->used = (uint32_t)used;
    r->first_free = n;
    r->wnd = pcb->snd_wnd;
    r->cwnd = pcb->cwnd;
    r->unsent = pcb->unsent != NULL;
    r->unacked = pcb->unacked != NULL;
    r->rtime_plus_one = pcb->rtime + 1;
    r->rto = pcb->rto;
    r->persist = pcb->persist_backoff;
    if (fv_current_input.ordinal && fv_current_input.ack == pcb->lastack &&
        fv_current_input.time >= r->full) {
        r->ack = fv_current_input.ack;
        r->seq = fv_current_input.seq;
        r->port = fv_current_input.port;
        r->input = fv_current_input.time;
        r->ordinal = fv_current_input.ordinal;
    }
}

// Return 25 fields. A missing bridge time, partial snapshot or discontinuous
// TX never borrows the neighboring packet's timestamp.
int fv_ack_for_byte(uint64_t byte, uint64_t *row) {
    int result = 0;
    pthread_mutex_lock(&fv_lock);
    uint64_t lo = fv_tx_count > FV_ACK_HISTORY ? fv_tx_count-FV_ACK_HISTORY : 0;
    uint64_t hi = fv_tx_count;
    while (!fv_invalid && !fv_tx_failed && lo < hi) {
        uint64_t k = lo+(hi-lo)/2;
        struct fv_tx x = fv_tx_history[k%FV_ACK_HISTORY];
        if (byte < x.start) hi = k;
        else if (byte >= x.end) lo = k+1;
        else {
            struct fv_release r = {0};
            uint64_t low = fv_index > FV_COUNT ? fv_index-FV_COUNT : 0, high = fv_index;
            while (low < high) {
                uint64_t i = low+(high-low)/2;
                struct fv_span *s = &fv_spans[i%FV_COUNT];
                if (byte < s->offset) high = i;
                else if (byte >= s->end) low = i+1;
                else { r = fv_release_history[i%FV_COUNT]; break; }
            }
            struct fv_sent_ack a = fv_bridge_history[r.ordinal%FV_ACK_HISTORY];
            uint64_t sent = r.ordinal && a.ordinal==r.ordinal && a.ack==r.ack &&
                a.seq==r.seq && a.port==r.port && a.time<=r.input ? a.time : 0;
            uint64_t v[] = {x.start,x.end,x.seq,x.time,r.full,r.start,r.end,r.ack,
                            sent,r.input,r.callback,r.wnd,r.cwnd,r.unsent,r.unacked,
                            r.rto,r.rtime_plus_one,r.persist,r.used,r.capacity,r.first_free,
                            r.full_wnd,r.full_cwnd,r.full_unsent,r.full_unacked};
            memcpy(row,v,sizeof v);
            result = 1;
            break;
        }
    }
    pthread_mutex_unlock(&fv_lock);
    return result;
}

// Match the first ACK after saturation to the first successful read that follows
// it. Later ACKs may arrive before the cooperative splice task can run.
static void fv_ack_publish(void) {
    fv_release_history[fv_index%FV_COUNT] = fv_pending_release;
    fv_pending_release = (struct fv_release){0};
}
