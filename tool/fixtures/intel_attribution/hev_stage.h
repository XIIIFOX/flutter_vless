// Isolated hosted test with exactly one connection per HEV worker.
// Only the worker touches counters outside fv_lock. Readers only copy a
// bounded snapshot. No packet contents, allocations or file I/O in the path.
#include <pthread.h>
#include <stdint.h>
#include <string.h>
#include <time.h>

#define FV_COUNT 4096
struct fv_span {
    uint64_t offset, end, enter, before_read, after_read, after_output;
    uint64_t previous, empty, full, last_ack, acknowledged, output_errors;
};
static pthread_mutex_t fv_lock = PTHREAD_MUTEX_INITIALIZER;
static struct fv_span fv_spans[FV_COUNT];
static struct fv_span fv_now;
static uint64_t fv_index;
static unsigned fv_active, fv_invalid;

static inline uint64_t fv_clock(void) {
    return clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
}

static void fv_start(void) {
    pthread_mutex_lock(&fv_lock);
    if (fv_active++) fv_invalid = 1;
    fv_index = 0;
    memset(&fv_now, 0, sizeof fv_now);
    pthread_mutex_unlock(&fv_lock);
}

static void fv_record(int error) {
    fv_now.after_output = fv_clock();
    if (error) fv_now.output_errors++;
    pthread_mutex_lock(&fv_lock);
    fv_spans[fv_index++ % FV_COUNT] = fv_now;
    pthread_mutex_unlock(&fv_lock);
    fv_now.previous = fv_now.after_output;
    fv_now.offset = fv_now.end;
    fv_now.empty = fv_now.full = 0;
}

// Binary search the most recent stream offsets. Never infer data outside them.
int fv_stage_for_byte(uint64_t byte, uint64_t *row) {
    int result = 0;
    pthread_mutex_lock(&fv_lock);
    uint64_t low = fv_index > FV_COUNT ? fv_index - FV_COUNT : 0;
    uint64_t high = fv_index;
    while (!fv_invalid && low < high) {
        uint64_t i = low + (high-low)/2;
        struct fv_span s = fv_spans[i % FV_COUNT];
        if (byte < s.offset) high=i;
        else if (byte >= s.end) low=i+1;
        else {
            uint64_t fields[] = {s.offset,s.end,s.enter,s.before_read,s.after_read,
                                 s.after_output,s.previous,s.empty,s.full,s.last_ack,
                                 s.acknowledged,s.output_errors};
            memcpy(row,fields,sizeof fields);
            result=1;
            break;
        }
    }
    pthread_mutex_unlock(&fv_lock);
    return result;
}

static void fv_finish(void) {
    // Allow a deferred read of the final block until the next connection.
    // Touching a second concurrent splice would invalidate the index.
    pthread_mutex_lock(&fv_lock);
    if (fv_active == 1) fv_active = 0;
    pthread_mutex_unlock(&fv_lock);
}
