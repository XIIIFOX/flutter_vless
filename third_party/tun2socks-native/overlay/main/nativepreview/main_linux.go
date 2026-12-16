//go:build linux

package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"os"
	"os/signal"
	"path/filepath"
	"syscall"
	"time"

	"github.com/xjasonlyu/tun2socks/v2/engine"
	"golang.org/x/sys/unix"
)

func receiveTUN(ctx context.Context, path string) (int, error) {
	return receivePrivateFD(ctx, path, validateTUN)
}

// The validator is fixed to validateTUN in the only executable callsite. The
// internal seam permits FD-ownership tests without opening any TUN or engine.
func receivePrivateFD(ctx context.Context, path string, validate func(int) error) (int, error) {
	if validate == nil {
		return -1, errPrivate
	}
	if !filepath.IsAbs(path) || len(path) > 100 || filepath.Base(path) != "tun-fd" {
		return -1, errPrivate
	}
	parent, err := os.Lstat(filepath.Dir(path))
	if err != nil || !parent.IsDir() || parent.Mode().Perm() != 0700 {
		return -1, errPrivate
	}
	return receiveOwnedFD(ctx, path, parent, validate)
}

func execute() int {
	flags := flag.NewFlagSet("private-forwarder", flag.ContinueOnError)
	flags.SetOutput(io.Discard)
	path := flags.String("sock-path", "", "")
	config := flags.String("config", "", "")
	if len(os.Args) != 5 || os.Args[1] == os.Args[3] ||
		(os.Args[1] != "-sock-path" && os.Args[1] != "-config") ||
		(os.Args[3] != "-sock-path" && os.Args[3] != "-config") || flags.Parse(os.Args[1:]) != nil || flags.NArg() != 0 {
		return 2
	}
	policy, err := readPolicy(*config)
	if err != nil {
		return 2
	}
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	go func() { _, _ = io.Copy(io.Discard, io.LimitReader(os.Stdin, 64)); cancel() }()
	fd, err := receiveTUN(ctx, *path)
	if err != nil {
		return 2
	}
	// fd ownership moves to the engine only on successful construction; its
	// private error API closes partial engine state on failure.
	key := &engine.Key{Device: fmt.Sprintf("fd://%d", fd), Proxy: policy.Proxy, MTU: policy.MTU, LogLevel: "silent", UDPTimeout: 15 * time.Second}
	if adopted, startErr := engine.StartNativePreview(key); startErr != nil {
		if !adopted {
			_ = unix.Close(fd)
		}
		return 2
	}
	_ = json.NewEncoder(os.Stdout).Encode(map[string]any{"schema": 1, "capability": "native-tun-forwarder-preview-1", "status": "started", "host_qualified": false})
	<-ctx.Done()
	if engine.StopNativePreview() != nil {
		return 2
	}
	_ = json.NewEncoder(os.Stdout).Encode(map[string]any{"schema": 1, "capability": "native-tun-forwarder-preview-1", "status": "stopped", "host_qualified": false})
	return 0
}

func main() { os.Exit(execute()) }
