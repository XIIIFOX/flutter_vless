"""Cancel only the pinned GeoDAT instance's downloader before joining cron.

The producer applies this to its disposable Core copy. All source hashes and
replacement boundaries are checked before the first write. No subprocesses,
network requests, module-cache access or global transport/context edits occur.
"""
import hashlib

UPSTREAM_SHA256 = {
    'app/geodata/geodata.go': '115715e1ee87bd0d2d92da036cf4ed8cfa5d21426cd34fe6f117c9504cbb16d4',
    'app/geodata/download.go': 'e249c1974ba8ddb63541c4c46bdcba2c0cd6ada9e83f83581a0d5df40ade6098',
}
PATHS = tuple(UPSTREAM_SHA256)


def replacements():
    # The pinned Core owns a private download context and cancels it
    # before waiting for cron. Keep that order and drain newly idle
    # HTTP/2 streams after the last scheduled download has returned.
    return [
        ('app/geodata/geodata.go', '''func (g *Instance) Close() error {
	g.mu.Lock()
	defer g.mu.Unlock()

	if g.cancel != nil {
		g.cancel()
	}
	if g.downloader != nil {
		g.downloader.httpsClient.CloseIdleConnections()
	}''', '''// NativeLifetimeCapability reports cancellation and idle-pool ownership.
func NativeLifetimeCapability() int64 { return 1 }

func (g *Instance) Close() error {
	g.mu.Lock()
	defer g.mu.Unlock()

	if g.cancel != nil {
		g.cancel()
	}
	g.downloader.closeIdleConnections()'''),
        ('app/geodata/geodata.go', '\t\t<-g.tasker.Stop().Done()\n\t}\n\n\tg.running = false',
         '\t\t<-g.tasker.Stop().Done()\n\t}\n\t// A cancelled active HTTP/2 stream may enter the pool after the first close.\n\tg.downloader.closeIdleConnections()\n\n\tg.running = false'),
        ('app/geodata/download.go', 'func (d *downloader) download(assets []*Asset) ([]stage, error) {',
         '''// This client/transport belongs exclusively to one GeoDAT instance.
func (d *downloader) closeIdleConnections() {
	if d != nil && d.httpsClient != nil { d.httpsClient.CloseIdleConnections() }
}

func (d *downloader) download(assets []*Asset) ([]stage, error) {'''),
    ]


def apply(root, replace):
    edits = replacements()
    for name, expected in UPSTREAM_SHA256.items():
        source = root / name
        if source.is_symlink() or not source.is_file() or hashlib.sha256(source.read_bytes()).hexdigest() != expected:
            raise ValueError('Pinned GeoDAT source mismatch: ' + name)
    for name, before, _ in edits:
        if (root / name).read_text().count(before) != 1:
            raise ValueError('Pinned GeoDAT lifetime boundary changed: ' + name)
    for name, before, after in edits:
        replace(name, before, after)
