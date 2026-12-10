/* Own-process test only. Allocate a uniquely tagged mapping, fault it in, free it. */
#include "macos_churn_vm.h"
#include <assert.h>

static struct churn_vm_snapshot snap;
static uint64_t tagged_dirty(void) {
    assert(churn_capture_vm(&snap) == KERN_SUCCESS);
    uint64_t dirty = 0;
    for (size_t i = 0; i < snap.groups; ++i)
        if (snap.entries[i].tag == VM_MEMORY_APPLICATION_SPECIFIC_16) dirty += snap.entries[i].dirty;
    return dirty;
}
int main(void) {
    mach_vm_address_t buffer = 0;
    const mach_vm_size_t size = 8 * 1024 * 1024;
    uint64_t before = tagged_dirty();
    assert(mach_vm_allocate(mach_task_self(), &buffer, size,
                            VM_FLAGS_ANYWHERE | VM_MAKE_TAG(VM_MEMORY_APPLICATION_SPECIFIC_16)) == KERN_SUCCESS);
    memset((void *)(uintptr_t)buffer, 0x55, size);
    uint64_t during = tagged_dirty();
    assert(during >= before + size);
    assert(fixture_emit_churn_vm("smoke", 0) == KERN_SUCCESS);
    assert(mach_vm_deallocate(mach_task_self(), buffer, size) == KERN_SUCCESS);
    assert(tagged_dirty() == before);
    return 0;
}
