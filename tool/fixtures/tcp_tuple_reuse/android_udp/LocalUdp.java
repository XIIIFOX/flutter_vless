package test.vless.tuple;

import android.os.SystemClock;
import java.io.*;
import java.net.*;
import java.security.SecureRandom;
import java.util.Arrays;
import java.util.BitSet;
import java.util.Random;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.locks.LockSupport;
import org.json.JSONObject;

/** Single authenticated SOCKS UDP ASSOCIATE. Never forwards or resolves a destination. */
final class LocalUdp implements AutoCloseable {
    private static final int SIZE = 1280, RATE = 4096, GROUP = 8, HISTORY = 32;
    private static final long NS = 1_000_000_000L;
    private static final byte[] HEADER = {0, 0, 0, 1, (byte)198, 18, 0, 10, 70, (byte)163};
    private final ServerSocket listener;
    private final DatagramSocket relay;
    private final byte[][] plain = new byte[256][SIZE];
    private final byte[][] wire = new byte[256][SIZE + HEADER.length];
    private final CountDownLatch start = new CountDownLatch(1);
    private volatile long begin, end;
    private volatile boolean cancel;
    private volatile int sent, bad, duplicate, reordered;
    private volatile long sendGap, maxGap;
    private static volatile LocalUdp active;

    // The test app records only aggregate values. No payload, IDs or endpoints.
    static void checkpoint(File dir, JSONObject row) throws Exception {
        LocalUdp source = active;
        if (source == null) throw new IOException("Missing owned UDP session");
        row.put("sent", source.sent).put("bad", source.bad).put("duplicates", source.duplicate)
                .put("reordered", source.reordered).put("max_gap_ns", source.maxGap)
                .put("send_gap_ns", source.sendGap);
        try (FileWriter log = new FileWriter(new File(dir, "progress.jsonl"), true)) {
            log.write(row.toString() + "\n");
        }
    }

    private Exception failure;

    LocalUdp() throws IOException {
        InetAddress loop = InetAddress.getByName("127.0.0.1");
        listener = new ServerSocket(0, 1, loop);
        try {
            relay = new DatagramSocket(0, loop);
            listener.setSoTimeout(6000);
        } catch (IOException e) {
            listener.close();
            throw e;
        }
        byte[] nonce = new byte[16];
        new SecureRandom().nextBytes(nonce);
        Random pattern = new Random(136);
        for (int i = 0; i < plain.length; ++i) {
            pattern.nextBytes(plain[i]);
            System.arraycopy(nonce, 0, plain[i], 4, nonce.length);
            System.arraycopy(HEADER, 0, wire[i], 0, HEADER.length);
            System.arraycopy(plain[i], 0, wire[i], HEADER.length, SIZE);
        }
    }

    int port() { return listener.getLocalPort(); }
    private static long now() { return SystemClock.elapsedRealtimeNanos(); }

    private static byte[] read(DataInputStream in, int n) throws IOException {
        byte[] b = new byte[n];
        in.readFully(b);
        return b;
    }

    private static void id(byte[] packet, int offset, int number) {
        packet[offset] = (byte)(number >>> 24);
        packet[offset + 1] = (byte)(number >>> 16);
        packet[offset + 2] = (byte)(number >>> 8);
        packet[offset + 3] = (byte)number;
    }

    private void qualify(Socket socket, DatagramSocket client, byte[] challenge) throws Exception {
        if (!socket.getInetAddress().getHostAddress().equals("127.0.0.1"))
            throw new IOException("Non-loopback control");
        socket.setSoTimeout(5000);
        DataInputStream in = new DataInputStream(socket.getInputStream());
        OutputStream out = socket.getOutputStream();
        if (in.readUnsignedByte() != 5) throw new IOException("SOCKS version");
        boolean auth = false;
        for (byte m : read(in, in.readUnsignedByte())) auth |= m == 2;
        if (!auth) throw new IOException("Password auth required");
        out.write(new byte[]{5, 2});
        if (in.readUnsignedByte() != 1 ||
                !Arrays.equals(read(in, in.readUnsignedByte()), "fixture".getBytes("US-ASCII")) ||
                !Arrays.equals(read(in, in.readUnsignedByte()), "ephemeral".getBytes("US-ASCII")))
            throw new IOException("Auth failed");
        out.write(new byte[]{1, 0});
        if (!Arrays.equals(read(in, 10), new byte[]{5, 3, 0, 1, 0, 0, 0, 0, 0, 0}))
            throw new IOException("Expected UDP ASSOCIATE");
        int port = relay.getLocalPort();
        out.write(new byte[]{5, 0, 0, 1, 127, 0, 0, 1, (byte)(port >>> 8), (byte)port});
        relay.setSoTimeout(5000);
        byte[] raw = new byte[SIZE + HEADER.length + 1];
        DatagramPacket request = new DatagramPacket(raw, raw.length);
        relay.receive(request);
        if (!request.getAddress().getHostAddress().equals("127.0.0.1") ||
                request.getLength() != SIZE + HEADER.length ||
                !Arrays.equals(HEADER, Arrays.copyOfRange(raw, 0, HEADER.length)) ||
                !Arrays.equals(challenge, Arrays.copyOfRange(raw, HEADER.length, request.getLength())))
            throw new IOException("Unexpected relay challenge");
        relay.connect(request.getSocketAddress());
        relay.send(request);
        DatagramPacket response = new DatagramPacket(raw, raw.length);
        client.receive(response);
        if (response.getLength() != SIZE || !Arrays.equals(challenge, Arrays.copyOf(raw, SIZE)))
            throw new IOException("Challenge reply");
    }

    private void send(int seconds) {
        try {
            DatagramPacket packet = new DatagramPacket(wire[0], wire[0].length, relay.getRemoteSocketAddress());
            long[] recent = new long[HISTORY];
            start.await();
            long previous = begin;
            for (int n = 0; n < seconds * RATE; n += GROUP) {
                int slot = (n / GROUP) % HISTORY;
                long due = begin + n * NS / RATE;
                if (n >= HISTORY * GROUP)
                    due = Math.max(due, recent[slot] + HISTORY * GROUP * NS / (2 * RATE));
                long left;
                while ((left = due - now()) > 0 && !cancel) LockSupport.parkNanos(left);
                long t = now();
                if (cancel || t >= begin + seconds * NS) break;
                recent[slot] = t;
                sendGap = Math.max(sendGap, t - previous);
                previous = t;
                for (int i = n; i < n + GROUP; i++) {
                    byte[] data = wire[i & 255];
                    id(data, HEADER.length, i);
                    packet.setData(data);
                    relay.send(packet);
                    sent++;
                }
            }
        } catch (Exception e) {
            failure = e;
        } finally {
            end = now();
        }
    }

    void measure(XrayChain chain, int seconds, JSONObject result) throws Exception {
        try (DatagramSocket client = new DatagramSocket()) {
            client.setReceiveBufferSize(2 * 1024 * 1024);
            client.setSoTimeout(6000);
            client.connect(InetAddress.getByName("198.18.0.10"), 18083);
            if (!client.getLocalAddress().getHostAddress().equals("10.77.0.2"))
                throw new IOException("Client missed test VPN");
            byte[] challenge = plain[255];
            id(challenge, 0, -1);
            client.send(new DatagramPacket(challenge, SIZE, client.getRemoteSocketAddress()));
            try (Socket control = listener.accept()) {
                qualify(control, client, challenge);
                result.put("qualified", true).put("sink_capacity", client.getReceiveBufferSize());
                receive(chain, seconds, result, client);
            }
        }
    }

    private void receive(XrayChain chain, int seconds, JSONObject result, DatagramSocket client) throws Exception {
        int count = seconds * RATE, highest = -1, received = 0;
        BitSet seen = new BitSet(count);
        byte[] bytes = new byte[SIZE + 1];
        DatagramPacket packet = new DatagramPacket(bytes, bytes.length);
        client.setSoTimeout(100);
        Thread sender = new Thread(() -> send(seconds));
        active = this;
        chain.start();
        sender.start();
        begin = now();
        long last = begin;
        start.countDown();
        try {
            while (true) {
                long t = now();
                if (t >= begin + (seconds + 4) * NS) throw new IOException("UDP deadline");
                if (end != 0 && t >= end + NS) break;
                packet.setLength(bytes.length);
                try {
                    client.receive(packet);
                } catch (SocketTimeoutException timeout) { continue; }
                t = now();
                int n = (bytes[0] << 24) | ((bytes[1] & 255) << 16) | ((bytes[2] & 255) << 8) | (bytes[3] & 255);
                if (packet.getLength() != SIZE || n < 0 || n >= count) { bad++; continue; }
                byte[] expected = plain[n & 255];
                id(expected, 0, n);
                if (!Arrays.equals(bytes, 0, SIZE, expected, 0, SIZE)) { bad++; continue; }
                if (seen.get(n)) { duplicate++; continue; }
                seen.set(n);
                if (n < highest) reordered++;
                highest = Math.max(highest, n);
                received++;
                chain.delivered.addAndGet(SIZE);
                maxGap = Math.max(maxGap, t - last);
                last = t;
            }
        } finally {
            cancel = true;
            sender.join(2000);
        }
        if (sender.isAlive() || failure != null) throw new IOException("UDP sender", failure);
        chain.finish(result);
        result.put("sent", sent).put("verified", received).put("planned", count)
                .put("duplicates", duplicate).put("bad", bad).put("reordered", reordered)
                .put("missing", sent - received).put("highest", highest)
                .put("firstMissing", Math.min(seen.nextClearBit(0), sent))
                .put("start_ns", begin).put("last_ns", last).put("end_ns", end)
                .put("send_gap_ns", sendGap).put("max_gap_ns", Math.max(maxGap, end - last));
    }

    @Override public void close() throws IOException {
        active = null;
        relay.close();
        listener.close();
    }
}
