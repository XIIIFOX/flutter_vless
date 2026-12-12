#ifndef FV_MACOS_CHURN_VM_H
#define FV_MACOS_CHURN_VM_H

#include <mach/mach.h>
#include <mach/mach_time.h>
#include <mach/mach_vm.h>
#include <inttypes.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

/* One entry per leaf mapping, summed by kernel tag and mapping attributes.
 * No object IDs, region addresses or other processes are reported. These
 * mapping observations are not the kernel's billed physical-footprint ledger. */
struct churn_vm_group {
    unsigned tag, external, share, writable, executable;
    uint64_t regions, virtual_bytes, resident, dirty, reusable, swapped, cow_private;
};
struct churn_vm_snapshot {
    task_vm_info_data_t task;
    uint64_t page_size, leaves, capture_ns;
    size_t groups;
    struct churn_vm_group entries[256];
};

/* Read the billed task ledger at the trigger, even when a complete page walk
 * must run on a separate queue. Each snapshot is owned by a single capture. */
static inline kern_return_t churn_begin_vm(struct churn_vm_snapshot *snap) {
    memset(snap, 0, sizeof(*snap));
    mach_msg_type_number_t count = TASK_VM_INFO_COUNT;
    kern_return_t kr = task_info(mach_task_self(), TASK_VM_INFO, (task_info_t)&snap->task, &count);
    if (kr != KERN_SUCCESS) return kr;
    if (count < TASK_VM_INFO_REV3_COUNT || snap->task.page_size <= 0) return KERN_INVALID_ARGUMENT;
    snap->page_size = (unsigned)snap->task.page_size;
    return KERN_SUCCESS;
}

static inline kern_return_t churn_walk_vm(struct churn_vm_snapshot *snap) {
    uint64_t started = mach_absolute_time();
    mach_msg_type_number_t count;
    kern_return_t kr;
    mach_vm_address_t cursor = 0;
    natural_t depth = 0;
    while (1) {
        vm_region_submap_info_data_64_t region = {0};
        count = VM_REGION_SUBMAP_INFO_COUNT_64;
        mach_vm_size_t size = 0;
        kr = mach_vm_region_recurse(mach_task_self(), &cursor, &size, &depth,
                                    (vm_region_recurse_info_t)&region, &count);
        if (kr == KERN_INVALID_ADDRESS) break;
        if (kr != KERN_SUCCESS) return kr;
        if (count < VM_REGION_SUBMAP_INFO_V1_COUNT_64 || !size) return KERN_INVALID_ARGUMENT;
        if (region.is_submap) {
            if (++depth > 64) return KERN_INVALID_ARGUMENT;
            continue;
        }
        unsigned writable = (region.protection & VM_PROT_WRITE) != 0;
        unsigned executable = (region.protection & VM_PROT_EXECUTE) != 0;
        size_t i = 0;
        for (; i < snap->groups; ++i) {
            struct churn_vm_group *g = &snap->entries[i];
            if (g->tag == region.user_tag && g->external == region.external_pager &&
                g->share == region.share_mode && g->writable == writable && g->executable == executable) break;
        }
        if (i == sizeof(snap->entries) / sizeof(snap->entries[0])) return KERN_NO_SPACE;
        if (i == snap->groups) ++snap->groups;
        struct churn_vm_group *g = &snap->entries[i];
        g->tag = region.user_tag; g->external = region.external_pager; g->share = region.share_mode;
        g->writable = writable; g->executable = executable;
        ++g->regions; ++snap->leaves;
        g->virtual_bytes += size;
        g->resident += region.pages_resident * snap->page_size;
        g->dirty += region.pages_dirtied * snap->page_size;
        g->reusable += region.pages_reusable * snap->page_size;
        g->swapped += region.pages_swapped_out * snap->page_size;
        g->cow_private += region.pages_shared_now_private * snap->page_size;
        if (cursor > UINT64_MAX - size) break;
        cursor += size;
    }
    mach_timebase_info_data_t timebase;
    if (mach_timebase_info(&timebase) != KERN_SUCCESS || !timebase.denom) return KERN_FAILURE;
    snap->capture_ns = (mach_absolute_time() - started) * timebase.numer / timebase.denom;
    return KERN_SUCCESS;
}

static inline kern_return_t churn_capture_vm(struct churn_vm_snapshot *snap) {
    kern_return_t result = churn_begin_vm(snap);
    return result == KERN_SUCCESS ? churn_walk_vm(snap) : result;
}

/* Format on the owner of stdout, after the walk is complete. */
static inline void churn_print_vm(const struct churn_vm_snapshot *s, const char *stage, int round) {
    const task_vm_info_data_t *t = &s->task;
    printf("MACOS_TCP_CHURN_VM={\"stage\":\"%s\",\"round\":%d,\"pid\":%d,\"capture_ns\":%" PRIu64
           ",\"page_size\":%" PRIu64 ",\"leaf_count\":%" PRIu64 ",\"task\":{", stage, round, getpid(),
           s->capture_ns, s->page_size, s->leaves);
    #define CHURN_VM_TASK_FIELD(field) printf("\"" #field "\":%" PRIu64 ",", (uint64_t)t->field)
    CHURN_VM_TASK_FIELD(phys_footprint);
    CHURN_VM_TASK_FIELD(resident_size);
    CHURN_VM_TASK_FIELD(internal);
    CHURN_VM_TASK_FIELD(external);
    CHURN_VM_TASK_FIELD(reusable);
    CHURN_VM_TASK_FIELD(compressed);
    CHURN_VM_TASK_FIELD(device);
    CHURN_VM_TASK_FIELD(purgeable_volatile_pmap);
    CHURN_VM_TASK_FIELD(ledger_purgeable_nonvolatile);
    CHURN_VM_TASK_FIELD(ledger_tag_network_nonvolatile);
    #undef CHURN_VM_TASK_FIELD
    printf("\"ledger_tag_network_nonvolatile_compressed\":%" PRId64 "},\"groups\":[",
           t->ledger_tag_network_nonvolatile_compressed);
    for (size_t i = 0; i < s->groups; ++i) {
        const struct churn_vm_group *g = &s->entries[i];
        printf("%s{\"tag\":%u,\"external\":%u,\"share\":%u,\"writable\":%u,\"executable\":%u,"
               "\"regions\":%" PRIu64 ",\"virtual_bytes\":%" PRIu64 ",\"resident\":%" PRIu64
               ",\"dirty\":%" PRIu64 ",\"reusable\":%" PRIu64 ",\"swapped\":%" PRIu64
               ",\"cow_private\":%" PRIu64 "}", i ? "," : "", g->tag, g->external, g->share,
               g->writable, g->executable, g->regions, g->virtual_bytes,
               g->resident, g->dirty, g->reusable, g->swapped, g->cow_private);
    }
    puts("]}");
    fflush(stdout);
}

static inline kern_return_t fixture_emit_churn_vm(const char *stage, int round) {
    static struct churn_vm_snapshot s;
    kern_return_t result = churn_capture_vm(&s);
    if (result == KERN_SUCCESS) churn_print_vm(&s, stage, round);
    return result;
}
#endif
