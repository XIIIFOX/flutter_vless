package test.vless.tuple;

import android.net.LocalSocket;
import android.net.LocalSocketAddress;
import android.net.VpnService;
import android.os.ParcelFileDescriptor;
import android.os.SystemClock;
import java.io.*;
import org.json.JSONObject;

/** One disposable VPN, one test package, one synthetic destination. */
public final class TupleVpn extends VpnService {
    private boolean running;
    @Override public int onStartCommand(android.content.Intent intent, int flags, int id) {
        if (!running) {
            running = true;
            new Thread(() -> {
                try {
                    execute(intent.getStringExtra("arm"), intent.getIntExtra("seconds", 0));
                } catch (Exception error) {
                    android.util.Log.e("TupleRun", "UDP test failed", error);
                } finally {
                    stopSelf();
                }
            }).start();
        }
        return START_NOT_STICKY;
    }

    private void execute(String arm, int seconds) throws Exception {
        if (prepare(this) != null || !arm.matches("stock|patched|readback|tuned|pause|guard") ||
                !android.os.Build.HARDWARE.startsWith("ranchu") || seconds < 5 ||
                seconds > 3600 || seconds % 5 != 0) throw new IOException("preflight");
        File dir = getDir("tuple", 0);
        android.system.Os.chmod(dir.getPath(), 0700);
        File config = new File(dir, "config.yaml"), path = new File(dir, "tuple.sock");
        File result = new File(getFilesDir(), "udp.json");
        if (result.exists() || path.exists()) throw new IOException("stale run");
        File progress = new File(dir, "progress.jsonl");
        if (progress.exists()) throw new IOException("previous checkpoints must be collected");
        File mode = new File(dir, "udp-mode"), sizes = new File(dir, "udp-capacity.json");
        boolean measured = !arm.matches("stock|patched");
        if (sizes.exists() || mode.exists()) throw new IOException("stale capacity measurement");
        if (measured) {
            try (FileWriter out = new FileWriter(mode)) { out.write(arm); }
        }
        JSONObject receipt = new JSONObject().put("arm", arm).put("seconds", seconds);
        try (LocalUdp peer = new LocalUdp();
                XrayChain chain = XrayChain.open(dir, getApplicationInfo().nativeLibraryDir, peer.port());
                ParcelFileDescriptor tun = new Builder().setSession("Local UDP test").setMtu(1500)
                        .addAddress("10.77.0.2", 32).addRoute("198.18.0.10", 32)
                        .addAllowedApplication(getPackageName()).establish()) {
            if (tun == null) throw new IOException("TUN unavailable");
            try (FileWriter out = new FileWriter(config)) {
                out.write("proxy: 'socks5://fixture:ephemeral@127.0.0.1:" + chain.port()
                        + "'\nmtu: 1500\nloglevel: error\n");
            }
            Process worker = chain.launch("tun", new ProcessBuilder(
                    getApplicationInfo().nativeLibraryDir + "/lib" + (measured ? "queue" : arm) + ".so",
                    "-sock-path", path.getPath(), "-config", config.getPath()));
            long deadline = SystemClock.elapsedRealtime() + 8000;
            while (!path.exists() && SystemClock.elapsedRealtime() < deadline && worker.isAlive())
                SystemClock.sleep(20);
            try (LocalSocket socket = new LocalSocket()) {
                socket.connect(new LocalSocketAddress(path.getPath(), LocalSocketAddress.Namespace.FILESYSTEM));
                socket.setFileDescriptorsForSend(new FileDescriptor[]{tun.getFileDescriptor()});
                socket.getOutputStream().write(32);
                socket.setFileDescriptorsForSend(null);
                socket.shutdownOutput();
            }
            SystemClock.sleep(800);
            peer.measure(chain, seconds, receipt);
            receipt.put("workerAlive", worker.isAlive());
            if (measured) {
                if (!sizes.isFile() || sizes.length() > 1024) throw new IOException("no readback");
                receipt.put("capacity", new JSONObject(new String(
                        java.nio.file.Files.readAllBytes(sizes.toPath()), java.nio.charset.StandardCharsets.UTF_8)));
            }
        } finally {
            mode.delete();
            sizes.delete();
            path.delete();
            config.delete();
        }
        File tmp = new File(getFilesDir(), "udp.tmp");
        try (FileWriter out = new FileWriter(tmp)) { out.write(receipt.toString()); }
        if (!tmp.renameTo(result)) throw new IOException("receipt rename");
    }
}
