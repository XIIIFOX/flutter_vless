// Only the synthetic source changes pace. Each pair transfers 150 MiB in 30 s.
// Alternate the order to avoid making the recovery arm consistently later.
private func replayDeadline(_ index: Int, total: Int, window673: Bool) -> Double {
    precondition(total == 14400 || total == 800 || (window673 && total == 288000))
    // The experimental hour has one three-minute replay at each end.
    // The intervening 54 minutes retain uniform deadlines.
    if total == 288000 && index >= 14400 && index < total - 14400 {
        return Double(index) / 80
    }
    let pair = index / 2400
    let position = index % 2400
    let second = position >= 1200
    if total == 800 || second != pair.isMultiple(of: 2) {
        return Double(index) / 80
    }
    let block = position % 1200
    let start = Double(index - block) / 80
    // Match the last two 25 MiB windows of each incident. For #671–673
    // absorb the extra 62 ms in the slow leg to keep a 15 s total. No
    // artificial pause or receiver sleep, just the observed recovery rate.
    let middle = window673 ? 3.479256702 : 6.10
    let last = window673 ? 2.417962984 : 3.55
    let first = 15 - middle - last
    if block < 400 { return start + Double(block) * first / 400 }
    if block < 800 { return start + first + Double(block - 400) * middle / 400 }
    return start + (15 - last) + Double(block - 800) * last / 400
}
