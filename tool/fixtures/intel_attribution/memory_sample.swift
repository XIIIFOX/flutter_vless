// Take one snapshot of this diagnostic process. No addresses or object IDs
// are retained. The task ledger is authoritative for RSS and footprint.
// Region counters can include shared pages and overlap one another.
private func residentBreakdown(walkRegions: Bool) -> [String: Any] {
    struct Tag {
        var regions: UInt64 = 0, mapped: UInt64 = 0, resident: UInt64 = 0
        var dirty: UInt64 = 0, swapped: UInt64 = 0, reusable: UInt64 = 0
        var privateResident: UInt64 = 0, cowPrivate: UInt64 = 0

        var fields: [String: UInt64] {
            ["regions": regions, "mapped_bytes": mapped, "resident_bytes": resident,
             "dirty_bytes": dirty, "swapped_bytes": swapped, "reusable_bytes": reusable,
             "private_region_resident_bytes": privateResident, "shared_now_private_bytes": cowPrivate]
        }
    }

    let start = ProcessInfo.processInfo.systemUptime
    let task = mach_task_self_
    var vm = task_vm_info_data_t()
    let words = MemoryLayout.size(ofValue: vm) / MemoryLayout<integer_t>.size
    var count = mach_msg_type_number_t(words)
    let status = withUnsafeMutablePointer(to: &vm) { ptr in
        ptr.withMemoryRebound(to: integer_t.self, capacity: words) {
            task_info(task, task_flavor_t(TASK_VM_INFO), $0, &count)
        }
    }
    guard status == KERN_SUCCESS, vm.page_size > 0 else {
        return ["complete": false, "task_error": status]
    }
    var heap = malloc_statistics_t()
    malloc_zone_statistics(nil, &heap)
    let page = UInt64(vm.page_size)
    var sample: [String: Any] = [
        "complete": true, "regions_sampled": walkRegions, "page_bytes": page,
        "rss_bytes": vm.resident_size, "footprint_bytes": vm.phys_footprint,
        "internal_bytes": vm.internal, "external_bytes": vm.external, "compressed_bytes": vm.compressed,
        "reusable_bytes": vm.reusable, "region_count": vm.region_count,
        "malloc_in_use_bytes": heap.size_in_use, "malloc_allocated_bytes": heap.size_allocated,
        "malloc_blocks": heap.blocks_in_use
    ]
    // Enumerating every mapping can block a receiving thread for hundreds of
    // milliseconds. Keep the task/allocator counters even when skipping the walk.
    guard walkRegions else {
        sample["sample_ms"] = (ProcessInfo.processInfo.systemUptime - start) * 1000
        return sample
    }
    var address: mach_vm_address_t = 0, size: mach_vm_size_t = 0
    var depth: natural_t = 0
    var skipped = 0
    var tags = [UInt32: Tag]()
    var result = KERN_FAILURE
    let capacity = MemoryLayout<vm_region_submap_info_data_64_t>.size / MemoryLayout<integer_t>.size
    // Restrict the walk to the task's top-level mappings. Shared submaps
    // such as dyld carry system-wide page counts and are costly to enumerate.
    for _ in 0..<65536 {
        var info = vm_region_submap_info_data_64_t()
        var n = mach_msg_type_number_t(capacity)
        result = withUnsafeMutablePointer(to: &info) { ptr in
            ptr.withMemoryRebound(to: integer_t.self, capacity: capacity) {
                mach_vm_region_recurse(task, &address, &size, &depth, $0, &n)
            }
        }
        guard result == KERN_SUCCESS else { break }
        guard size > 0, address <= UInt64.max - size else { break }
        if info.is_submap != 0 {
            skipped += 1
            address += size
            continue
        }
        var tag = tags[info.user_tag] ?? Tag()
        tag.regions += 1
        tag.mapped += size
        tag.resident += UInt64(info.pages_resident) * page
        tag.dirty += UInt64(info.pages_dirtied) * page
        tag.swapped += UInt64(info.pages_swapped_out) * page
        tag.reusable += UInt64(info.pages_reusable) * page
        tag.cowPrivate += UInt64(info.pages_shared_now_private) * page
        if info.share_mode == SM_PRIVATE {
            tag.privateResident += UInt64(info.pages_resident) * page
        }
        tags[info.user_tag] = tag
        address += size
    }
    sample["tags"] = Dictionary(uniqueKeysWithValues: tags.map { (String($0.key), $0.value.fields) })
    sample["complete"] = result == KERN_INVALID_ADDRESS
    sample["walk_status"] = result
    sample["skipped_submaps"] = skipped
    sample["sample_ms"] = (ProcessInfo.processInfo.systemUptime - start) * 1000
    return sample
}
