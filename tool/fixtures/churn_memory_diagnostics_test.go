package XRay

import (
	"compress/gzip"
	"encoding/json"
	"io"
	"os"
	"path/filepath"
	"runtime/metrics"
	"testing"
)

func TestChurnOverlayReturnsMemoryClassesAndSampledProfile(t *testing.T) {
	var values map[string]uint64
	if err := json.Unmarshal([]byte(GetChurnRuntimeMetrics()), &values); err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{
		"/memory/classes/heap/objects:bytes", "/memory/classes/heap/free:bytes",
		"/memory/classes/heap/unused:bytes", "/memory/classes/heap/released:bytes", "/memory/classes/total:bytes",
	} {
		if _, ok := values[name]; !ok {
			t.Fatalf("missing memory metric %s", name)
		}
	}
	sample := []metrics.Sample{{Name: "/gc/cycles/forced:gc-cycles"}}
	metrics.Read(sample)
	before := sample[0].Value.Uint64()
	for _, action := range []string{"gc", "return_pages"} {
		if RunChurnMemoryDiagnostic(action) != action {
			t.Fatalf("intervention failed: %s", action)
		}
	}
	metrics.Read(sample)
	if sample[0].Value.Uint64()-before < 2 || RunChurnMemoryDiagnostic("invalid") != "" {
		t.Fatal("expected two explicit GC cycles and rejection of unknown actions")
	}
	path := filepath.Join(t.TempDir(), "heap.pprof")
	if result := WriteChurnHeapProfile(path); result != "ok" {
		t.Fatal(result)
	}
	if WriteChurnHeapProfile(path) == "ok" {
		t.Fatal("overwrote a previous heap snapshot")
	}
	f, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	reader, err := gzip.NewReader(f)
	if err != nil {
		t.Fatal(err)
	}
	defer reader.Close()
	data, err := io.ReadAll(reader)
	if err != nil || len(data) == 0 {
		t.Fatalf("invalid Go heap profile: %v", err)
	}
}
