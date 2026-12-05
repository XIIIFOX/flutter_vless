//go:build macos || (darwin && !ios)

package XRay

import "unsafe"

const desktopFixtureSlabBytes = 16 << 20

type desktopFixtureNode struct {
	next *desktopFixtureNode
	data [120]byte
}

var desktopFixtureSlabs [][]desktopFixtureNode

// SetDesktopRetentionFixtureSlabs is available only in the scratch SDK. The
// standalone Obj-C fixture calls it serially while forwarding real test data.
func SetDesktopRetentionFixtureSlabs(slabs int64) int64 {
	if slabs < 0 || slabs > 6 {
		return -1
	}
	if len(desktopFixtureSlabs) > int(slabs) {
		clear(desktopFixtureSlabs[slabs:])
		desktopFixtureSlabs = desktopFixtureSlabs[:slabs]
	}
	nodeSize := int(unsafe.Sizeof(desktopFixtureNode{}))
	for len(desktopFixtureSlabs) < int(slabs) {
		block := make([]desktopFixtureNode, desktopFixtureSlabBytes/nodeSize)
		for index := range block {
			next := index + 1
			if next == len(block) {
				next = 0
			}
			block[index].next = &block[next]
			block[index].data[0] = byte(index)
		}
		desktopFixtureSlabs = append(desktopFixtureSlabs, block)
	}
	return int64(len(desktopFixtureSlabs) * (desktopFixtureSlabBytes / nodeSize) * nodeSize)
}
