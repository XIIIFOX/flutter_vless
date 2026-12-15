package test.vless.tuple;

import android.net.LocalSocket;
import android.net.LocalSocketAddress;
import android.net.VpnService;
import android.os.ParcelFileDescriptor;
import android.os.SystemClock;
import java.io.*;
import java.net.*;
import java.util.*;
import java.util.concurrent.*;
import org.json.*;

public final class TupleVpn extends VpnService {
    private boolean running;

    private static long now() {
        return SystemClock.elapsedRealtime();
    }

    @Override
    public int onStartCommand(android.content.Intent intent, int flags, int id) {
        if (!running) {
            running = true;
            new Thread(() -> {
                try {
                    runArm(intent.getStringExtra("arm"), intent.getBooleanExtra("bulk", false),
                            intent.getBooleanExtra("xray", false));
                } catch (Exception e) {
                    android.util.Log.e("TupleRun", "run failed", e);
                } finally {
                    stopSelf();
                }
            }).start();
        }
        return START_NOT_STICKY;
    }

    private JSONObject exchange(int n, int port, long due, XrayChain chain) throws Exception {
        JSONObject r = new JSONObject().put("id", n).put("port", port).put("late_ms", now() - due);
        String stage = "bind";
        long start = now();
        try (Socket s = new Socket()) {
            s.setReuseAddress(true);
            s.bind(new InetSocketAddress("10.77.0.2", port));
            stage = "connect";
            s.connect(new InetSocketAddress("198.18.0.10", 18083), 8000);
            r.put("connect_ms", now() - start);
            s.setSoTimeout(8000);
            stage = "exchange";
            byte[] out = new byte[16], in = new byte[16];
            new Random(n + 7300).nextBytes(out);
            s.getOutputStream().write(out);
            DataInputStream reader = new DataInputStream(s.getInputStream());
            reader.readFully(in);
            long arrived = now();
            if (!Arrays.equals(in, out) || reader.read() != -1)
                throw new IOException("payload");
            if (chain != null) {
                r.put("payload_ms", arrived - start).put("wait_eof_ms", now() - arrived);
            }
            r.put("verified", true);
            if (chain != null) chain.delivered.addAndGet(in.length);
        } catch (Exception e) {
            r.put("failure", stage).put("error", e.getClass().getSimpleName());
        }
        return r.put("total_ms", now() - start);
    }

    private void runArm(String arm, boolean bulk, boolean xray) throws Exception {
        if (prepare(this) != null || !arm.matches("stock|patched|published"))
            throw new IOException("preflight");
        File dir = getDir("tuple", 0);
        android.system.Os.chmod(dir.getPath(), 0700);
        File config = new File(dir, "config.yaml"), path = new File(dir, "tuple.sock");
        if (path.exists())
            throw new IOException("stale");
        JSONObject receipt = new JSONObject().put("arm", arm);
        try (LocalPeer peer = new LocalPeer(bulk);
                XrayChain chain = xray
                        ? XrayChain.open(dir, getApplicationInfo().nativeLibraryDir, peer.port())
                        : null;
                ParcelFileDescriptor tun = new Builder()
                        .setSession("Local tuple test")
                        .setMtu(1500)
                        .addAddress("10.77.0.2", 32)
                        .addRoute("198.18.0.10", 32)
                        .addAllowedApplication(getPackageName())
                        .establish()) {
            if (tun == null) throw new IOException("TUN unavailable");
            try (FileWriter out = new FileWriter(config)) {
                int proxy = xray ? chain.port() : peer.port();
                out.write("proxy: 'socks5://fixture:ephemeral@127.0.0.1:" + proxy
                        + "'\nmtu: 1500\nloglevel: error\n");
            }
            ProcessBuilder builder =
                    new ProcessBuilder(getApplicationInfo().nativeLibraryDir + "/lib" + arm + ".so",
                            "-sock-path", path.getPath(), "-config", config.getPath())
                            .directory(dir)
                            .redirectErrorStream(true)
                            .redirectOutput(new File(dir, "worker.log"));
            Process worker = xray ? chain.launch("tun", builder) : builder.start();
            ExecutorService pool = Executors.newCachedThreadPool();
            try {
                long until = now() + 8000;
                while (!path.exists() && now() < until && worker.isAlive()) {
                    SystemClock.sleep(20);
                }
                if (!worker.isAlive())
                    throw new IOException("worker exit " + worker.exitValue());
                try (LocalSocket socket = new LocalSocket()) {
                    socket.connect(new LocalSocketAddress(
                            path.getPath(), LocalSocketAddress.Namespace.FILESYSTEM));
                    socket.setFileDescriptorsForSend(
                            new FileDescriptor[] {tun.getFileDescriptor()});
                    socket.getOutputStream().write(32);
                    socket.setFileDescriptorsForSend(null);
                    socket.shutdownOutput();
                }
                SystemClock.sleep(800);
                int startPort = arm.equals("published") ? 31000
                        : arm.equals("stock") ? 32000 : 33000;
                JSONArray rows = new JSONArray();
                if (bulk) {
                    try (Socket s = new Socket()) {
                        s.connect(new InetSocketAddress("198.18.0.10", 18083), 8000);
                        s.setSoTimeout(8000);
                        DataInputStream reader = new DataInputStream(s.getInputStream());
                        byte[] ref = new byte[65536], buf = new byte[65536];
                        new Random(310).nextBytes(ref);
                        if (xray) chain.start();
                        long start = now(), last = start, max = 0;
                        s.getOutputStream().write(new byte[16]);
                        for (int i = 0; i < 4800; i++) {
                            ref[0] = (byte) (i >> 8);
                            ref[1] = (byte) i;
                            reader.readFully(buf);
                            if (!Arrays.equals(ref, buf))
                                throw new IOException("bad block");
                            if (xray) chain.delivered.addAndGet(buf.length);
                            long current = now();
                            max = Math.max(max, current - last);
                            last = current;
                        }
                        if (reader.read() != -1)
                            throw new IOException("extra data");
                        receipt.put("verifiedBytes", 4800L * 65536)
                                .put("start_ms", start)
                                .put("end_ms", last)
                                .put("maxGap_ms", max)
                                .put("throughEOF_ms", now() - start);
                    }
                } else {
                    if (xray) chain.start();
                    int waves = xray && !arm.equals("published") ? 6 : arm.equals("patched") ? 3 : 1;
                    for (int wave = 0; wave < waves; wave++) {
                        List<Future<JSONObject>> results = new ArrayList<>();
                        long t = now();
                        for (int i = 0; i < 200; i++) {
                            final int n = i + wave * 200;
                            // Reuse the first 20 source ports after ten seconds.
                            final int port =
                                    startPort + wave * 200 + (i >= 100 && i < 120 ? i - 100 : i);
                            long due = t + i * 100;
                            if (due > now())
                                SystemClock.sleep(due - now());
                            results.add(pool.submit(() -> exchange(n, port, due, chain)));
                        }
                        for (Future<JSONObject> f : results) {
                            rows.put(f.get(20, TimeUnit.SECONDS));
                        }
                    }
                }
                if (xray) chain.finish(receipt);
                SystemClock.sleep(500);
                receipt.put("rows", rows)
                        .put("replies", peer.replies.get())
                        .put("peerErrors", peer.errors.get())
                        .put("workerAlive", worker.isAlive());
            } finally {
                pool.shutdownNow();
                worker.destroy();
                if (!worker.waitFor(3, TimeUnit.SECONDS)) {
                    worker.destroyForcibly();
                    worker.waitFor();
                }
                path.delete();
                config.delete();
            }
        }
        String file = arm + (xray ? "-ws" : "") + (bulk ? "-bulk" : "") + ".json";
        try (FileWriter out = new FileWriter(new File(getFilesDir(), file))) {
            out.write(receipt.toString());
        }
    }
}
