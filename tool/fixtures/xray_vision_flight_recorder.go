//go:build darwin && flutter_vless_fixture_flight

// Test-only tracing hook for a separately built Xray loopback client.
package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"os/signal"
	"path/filepath"
	"runtime/trace"
	"syscall"
	"time"
)

const fixtureTraceOutputCap = 4 << 20

func init() {
	dir := os.Getenv("FLUTTER_VLESS_FIXTURE_TRACE_DIR")
	if dir == "" {
		return
	}
	record := os.Getenv("FLUTTER_VLESS_FIXTURE_TRACE_ENABLED") == "1"
	control := make(chan os.Signal, 2)
	signal.Notify(control, syscall.SIGUSR1, syscall.SIGUSR2)
	go func() {
		defer signal.Stop(control)
		for <-control != syscall.SIGUSR2 {
		}
		var recorder *trace.FlightRecorder
		if record {
			recorder = trace.NewFlightRecorder(trace.FlightRecorderConfig{
				MinAge: 20 * time.Second, MaxBytes: 2 << 20,
			})
			if err := recorder.Start(); err != nil {
				fmt.Fprintln(os.Stderr, "FLIGHT_ERROR:", err)
				return
			}
			trace.Log(context.Background(), "owned-vision-fixture", "measurement-start")
		}
		fmt.Fprintf(os.Stderr, "FLIGHT_ARMED=%t\n", record)
		for <-control != syscall.SIGUSR1 {
		}
		started := time.Now()
		if recorder != nil {
			trace.Log(context.Background(), "owned-vision-fixture", "capture-trigger")
			count, err := writeFixtureTrace(dir, recorder)
			recorder.Stop()
			if err != nil {
				fmt.Fprintln(os.Stderr, "FLIGHT_ERROR:", err)
				return
			}
			fmt.Fprintf(os.Stderr, "FLIGHT_RESULT bytes=%d elapsed_ns=%d\n", count, time.Since(started).Nanoseconds())
		} else {
			fmt.Fprintln(os.Stderr, "FLIGHT_RESULT bytes=0 elapsed_ns=0")
		}
	}()
}

type fixtureTraceWriter struct {
	writer io.Writer
	remain int64
}

func (w *fixtureTraceWriter) Write(data []byte) (int, error) {
	if int64(len(data)) > w.remain {
		return 0, errors.New("fixture trace exceeds the file cap")
	}
	n, err := w.writer.Write(data)
	w.remain -= int64(n)
	if err == nil && n != len(data) {
		err = io.ErrShortWrite
	}
	return n, err
}

func writeFixtureTrace(dir string, recorder *trace.FlightRecorder) (int64, error) {
	tmp, err := os.CreateTemp(dir, ".flight-trace-")
	if err != nil {
		return 0, err
	}
	defer os.Remove(tmp.Name())
	defer tmp.Close()
	writer := &fixtureTraceWriter{writer: tmp, remain: fixtureTraceOutputCap}
	count, err := recorder.WriteTo(writer)
	if err != nil {
		return 0, err
	}
	if count == 0 || count != fixtureTraceOutputCap-writer.remain {
		return 0, errors.New("fixture trace is incomplete")
	}
	if err := tmp.Close(); err != nil {
		return 0, err
	}
	if err := os.Link(tmp.Name(), filepath.Join(dir, "event.trace")); err != nil {
		return 0, err
	}
	return count, nil
}
