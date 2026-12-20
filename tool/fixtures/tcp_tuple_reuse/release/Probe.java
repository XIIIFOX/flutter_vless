package test.vless.release;

import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.security.cert.Certificate;
import java.security.cert.CertificateFactory;
import java.util.*;
import java.util.concurrent.*;
import javax.net.ssl.*;
import org.json.JSONArray;
import org.json.JSONObject;

/** Separate emulator client. Never starts a VPN, Xray, or its own proxy. */
public final class Probe {
    private static final String TUN = "26.26.26.1";
    private static final String TARGET = "10.0.2.2";
    private static final String HOST = "protocol-fixture.invalid";
    private static final int PORT = 18083, TIMEOUT = 8000, WAVE = 200;
    private static final int UP = 5120, DOWN = 8192, BLOCK = 1024 * 1024, BLOCKS = 300;
    private final int indexedSeconds;
    private final String transport, token;
    private final SSLSocketFactory factory;
    private final byte[] der;

    private Probe(JSONObject fixture, int indexedSeconds) throws Exception {
        this.indexedSeconds = indexedSeconds;
        transport = fixture.getString("transport");
        token = fixture.getString("token");
        if (!transport.matches("vless-(websocket-tls|xhttp-h2-tls|raw-reality-vision)")
                || !token.matches("[a-f0-9]{32}"))
            throw new IllegalArgumentException("Expected a VLESS soak fixture");
        der = Base64.getDecoder().decode(fixture.getString("certificate"));
        Certificate cert = CertificateFactory.getInstance("X.509")
                .generateCertificate(new ByteArrayInputStream(der));
        KeyStore store = KeyStore.getInstance(KeyStore.getDefaultType());
        store.load(null, null);
        store.setCertificateEntry("origin", cert);
        TrustManagerFactory trust = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
        trust.init(store);
        SSLContext context = SSLContext.getInstance("TLS");
        context.init(null, trust.getTrustManagers(), null);
        factory = context.getSocketFactory();
    }

    private static long now() {
        return TimeUnit.NANOSECONDS.toMillis(android.os.SystemClock.elapsedRealtimeNanos());
    }

    private static byte[] body(int id, int length) {
        byte[] bytes = new byte[length];
        for (int i = 0; i < length; i++) {
            bytes[i] = (byte) (i < 4 ? id >>> (24 - 8 * i) : id * 31 + i * 17 + i / 257);
        }
        return bytes;
    }

    private static void verify(DataInputStream in, byte[] buffer, byte[] expected) throws IOException {
        in.readFully(buffer);
        if (!Arrays.equals(buffer, expected)) throw new IOException("Unexpected bytes");
    }

    private void transfer(SSLSocket tls, JSONObject row, int id, long start, boolean bulk)
            throws Exception {
        int blocks = indexedSeconds == 0 ? BLOCKS : indexedSeconds * 5;
        String path = indexedSeconds == 0 ? "/bulkstream/60" : "/indexed/" + indexedSeconds;
        String request = (bulk ? "GET " + path : "POST /tcp-churn/" + id)
                + " HTTP/1.1\r\nHost: " + TARGET + ":" + PORT + "\r\n"
                + (bulk ? "" : "Content-Length: " + UP + "\r\n") + "Connection: close\r\n\r\n";
        String header = "HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: "
                + (bulk ? (long) BLOCK * blocks : DOWN) + "\r\nX-Fixture-Token: " + token + "\r\n"
                + (bulk ? "" : "X-Churn-Id: " + id + "\r\n") + "\r\n";
        OutputStream out = tls.getOutputStream();
        DataInputStream in = new DataInputStream(new BufferedInputStream(tls.getInputStream()));
        row.put("stage", "write");
        out.write(request.getBytes(StandardCharsets.US_ASCII));
        if (!bulk) out.write(body(id, UP));
        out.flush();
        row.put("stage", "header");
        verify(in, new byte[header.length()], header.getBytes(StandardCharsets.US_ASCII));
        row.put("header_ms", now() - start).put("stage", "payload");
        if (bulk) {
            long first = android.os.SystemClock.elapsedRealtimeNanos(), last = first, max = 0;
            row.put("first_ns", first).put("indexed_seconds", indexedSeconds);
            byte[] expected = new byte[BLOCK], actual = new byte[BLOCK];
            for (int i = 0; i < BLOCK; i++) expected[i] = (byte) (i * 17 + i / 257);
            JSONArray offsets = new JSONArray();
            row.put("block_us", offsets);
            for (int i = 1; i <= blocks; i++) {
                if (indexedSeconds != 0) {
                    for (int j = 0; j < 4; j++) expected[j] = (byte) (i >>> (24 - 8 * j));
                }
                verify(in, actual, expected);
                long stamp = android.os.SystemClock.elapsedRealtimeNanos();
                offsets.put((stamp - first) / 1000);
                max = Math.max(max, stamp - last);
                last = stamp;
                row.put("verified_bytes", (long) i * BLOCK);
                if (indexedSeconds != 0 && i % 50 == 0)
                    System.err.println("VERIFIED blocks=" + i + " elapsed_us=" + (stamp - first) / 1000
                            + " max_gap_us=" + max / 1000);
            }
            double seconds = (last - first) / 1e9;
            double rate = 8.0 * BLOCK * blocks / seconds / 1e6;
            row.put("transfer_s", seconds).put("mbps", rate).put("max_gap_ms", max / 1e6)
                    .put("timing_ok", rate >= 41.93 && max < 1_000_000_000L);
        } else {
            verify(in, new byte[DOWN], body(id, DOWN));
            row.put("verified_bytes", DOWN);
        }
        row.put("payload_ms", now() - start).put("stage", "eof");
        if (in.read() != -1) throw new IOException("Trailing data");
        row.put("eof_ms", now() - start).put("stage", "close");
    }

    private JSONObject exchange(int id, int port, long due, boolean reuse, boolean bulk)
            throws Exception {
        long start = now();
        JSONObject row = new JSONObject().put("id", id).put("port", port).put("reuse", reuse)
                .put("start_ms", start).put("late_ms", start - due).put("stage", "bind");
        try (Socket raw = new Socket(Proxy.NO_PROXY)) {
            raw.setReuseAddress(true);
            raw.bind(new InetSocketAddress(TUN, port));
            row.put("stage", "connect");
            raw.connect(new InetSocketAddress(TARGET, PORT), TIMEOUT);
            row.put("connect_ms", now() - start).put("stage", "route");
            if (!TUN.equals(raw.getLocalAddress().getHostAddress()) || raw.getLocalPort() != port)
                throw new IOException("Unexpected source socket");
            row.put("source_is_tun", true).put("stage", "tls");
            raw.setSoTimeout(TIMEOUT);
            try (SSLSocket tls = (SSLSocket) factory.createSocket(raw, HOST, PORT, true)) {
                tls.setEnabledProtocols(new String[]{"TLSv1.3"});
                SSLParameters params = tls.getSSLParameters();
                params.setEndpointIdentificationAlgorithm("HTTPS");
                params.setServerNames(Collections.singletonList(new SNIHostName(HOST)));
                tls.setSSLParameters(params);
                tls.setSoTimeout(TIMEOUT);
                tls.startHandshake();
                if (!Arrays.equals(tls.getSession().getPeerCertificates()[0].getEncoded(), der))
                    throw new SSLException("Unexpected certificate");
                row.put("tls_ms", now() - start);
                transfer(tls, row, id, start, bulk);
            }
        } catch (Exception e) {
            return row.put("verified", false).put("error", e.getClass().getSimpleName())
                    .put("total_ms", now() - start);
        }
        return row.put("verified", true).put("stage", "done").put("total_ms", now() - start);
    }

    private static int portFor(int base, int id) {
        int i = id % WAVE;
        return base + id - (i >= 100 && i < 120 ? 100 : 0);
    }

    private JSONObject run(String mode, int base, int waves) throws Exception {
        long start = now();
        JSONArray rows = new JSONArray();
        boolean churn = mode.equals("churn");
        if (churn) {
            // A stalled earlier connect must not delay the rest of the wave.
            ExecutorService pool = Executors.newCachedThreadPool();
            try {
                for (int wave = 0; wave < waves; wave++) {
                    List<Future<JSONObject>> results = new ArrayList<>();
                    long epoch = now();
                    for (int i = 0; i < WAVE; i++) {
                        int id = wave * WAVE + i;
                        int port = portFor(base, id);
                        long due = epoch + i * 100L;
                        long delay = due - now();
                        if (delay > 0) Thread.sleep(delay);
                        results.add(pool.submit(() -> exchange(id, port, due, port != base + id, false)));
                    }
                    for (Future<JSONObject> f : results) rows.put(f.get(35, TimeUnit.SECONDS));
                }
            } finally {
                pool.shutdownNow();
                if (!pool.awaitTermination(8, TimeUnit.SECONDS))
                    throw new IOException("Unfinished client tasks");
            }
        } else {
            rows.put(exchange(799, base, start, false, (mode.equals("bulk") || mode.equals("indexed"))));
        }

        int fresh = 0, repeated = 0, freshOk = 0, repeatedOk = 0;
        boolean timingOk = true;
        for (int i = 0; i < rows.length(); i++) {
            JSONObject row = rows.getJSONObject(i);
            boolean valid = row.getBoolean("verified");
            if (row.getBoolean("reuse")) {
                JSONObject first = rows.getJSONObject(i - 100);
                long delta = row.getLong("start_ms") - first.getLong("start_ms");
                boolean paired = first.getBoolean("verified") && first.getInt("port") == row.getInt("port")
                        && first.getLong("total_ms") < delta;
                row.put("reuse_after_ms", delta).put("paired", paired);
                repeated++;
                if (paired && valid) repeatedOk++;
            } else {
                fresh++;
                if (valid) freshOk++;
            }
            timingOk &= row.optBoolean("timing_ok", true);
        }
        boolean delivered = freshOk == fresh && repeatedOk == repeated;
        return new JSONObject().put("transport", transport).put("mode", mode).put("base_port", base)
                .put("start_ms", start).put("end_ms", now()).put("rows", rows)
                .put("fresh", fresh).put("fresh_ok", freshOk)
                .put("reused", repeated).put("reused_ok", repeatedOk)
                .put("delivered", delivered).put("passed", delivered && timingOk);
    }

    public static void main(String[] args) throws Exception {
        boolean churn = args.length == 3 && args[0].equals("churn");
        boolean indexed = args.length == 3 && args[0].equals("indexed");
        if (!churn && !indexed && !(args.length == 2 && args[0].matches("smoke|bulk")))
            throw new IllegalArgumentException("churn BASE WAVES | bulk PORT | indexed PORT 10|3600 | smoke PORT");
        int base = Integer.parseInt(args[1]);
        int waves = churn ? Integer.parseInt(args[2]) : 1;
        int seconds = indexed ? Integer.parseInt(args[2]) : 0;
        if (indexed && seconds != 10 && seconds != 3600)
            throw new IllegalArgumentException("Expected 10 or 3600 seconds");
        if (base < 1024 || waves < 1 || waves > 3 || base > 65536 - (churn ? WAVE * waves : 1))
            throw new IllegalArgumentException("Invalid client port range or wave count");
        String line = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.US_ASCII)).readLine();
        if (line == null || line.length() > 32768) throw new IOException("Missing soak fixture");
        JSONObject manifest = new JSONObject(new String(Base64.getUrlDecoder().decode(line), StandardCharsets.UTF_8));
        JSONObject receipt = new Probe(manifest, seconds).run(args[0], base, waves);
        System.out.println(receipt);
        System.out.flush();
        if (!receipt.getBoolean("passed")) System.exit(1);
    }
}
