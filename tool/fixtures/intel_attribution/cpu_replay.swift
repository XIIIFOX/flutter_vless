// Only the synthetic source changes pace. Each pair transfers 150 MiB in 30 s.
// Alternate the order to avoid making the recovery arm consistently later.
private func replayDeadline(_ index: Int, total: Int) -> Double {
    precondition(total == 14400 || total == 800)
    let pair = index / 2400
    let position = index % 2400
    let second = position >= 1200
    if total == 800 || second != pair.isMultiple(of: 2) {
        return Double(index) / 80
    }
    let block = position % 1200
    let start = Double(index - block) / 80
    // 25 MiB per interval. Model the volume and duration of windows 367/368,
    // without inducing a pause or asking the receiver to sleep.
    if block < 400 { return start + Double(block) * 5.35 / 400 }
    if block < 800 { return start + 5.35 + Double(block - 400) * 6.10 / 400 }
    return start + 11.45 + Double(block - 800) * 3.55 / 400
}
