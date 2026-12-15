package test.vless.tuple;

import java.io.BufferedInputStream;
import java.io.Closeable;
import java.io.DataInputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

/** Emulator-only SOCKS fixture. No outbound connection or name resolution. */
final class LocalPeer implements AutoCloseable {
    final AtomicInteger replies = new AtomicInteger();
    final AtomicInteger errors = new AtomicInteger();

    private static final byte[] USER = "fixture".getBytes(StandardCharsets.US_ASCII);
    private static final byte[] PASS = "ephemeral".getBytes(StandardCharsets.US_ASCII);
    private static final byte[] DEST = {(byte) 198, 18, 0, 10};
    private final ServerSocket listener;
    private final Set<Socket> clients = new HashSet<>();
    // One acceptor and at most sixteen clients waiting for the reverse FIN.
    private final ThreadPoolExecutor pool =
            new ThreadPoolExecutor(17, 17, 0, TimeUnit.MILLISECONDS, new ArrayBlockingQueue<>(128));

    private final boolean bulk;

    LocalPeer(boolean bulk) throws IOException {
        this.bulk = bulk;
        listener = new ServerSocket(0, 128, InetAddress.getByAddress(new byte[] {127, 0, 0, 1}));
        pool.execute(this::accept);
    }

    int port() {
        return listener.getLocalPort();
    }

    private void accept() {
        while (!listener.isClosed()) {
            final Socket socket;
            try {
                socket = listener.accept();
            } catch (IOException e) {
                if (!listener.isClosed())
                    errors.incrementAndGet();
                return;
            }
            synchronized (clients) {
                if (listener.isClosed()) {
                    dispose(socket);
                    return;
                }
                clients.add(socket);
                try {
                    pool.execute(() -> exchange(socket));
                } catch (RejectedExecutionException e) {
                    clients.remove(socket);
                    dispose(socket);
                    errors.incrementAndGet();
                }
            }
        }
    }

    private static byte[] read(DataInputStream in, int length) throws IOException {
        byte[] bytes = new byte[length];
        in.readFully(bytes);
        return bytes;
    }

    private void exchange(Socket socket) {
        try {
            socket.setSoTimeout(3000);
            socket.setTcpNoDelay(true);
            DataInputStream in =
                    new DataInputStream(new BufferedInputStream(socket.getInputStream(), 512));
            OutputStream out = socket.getOutputStream();
            if (in.readUnsignedByte() != 5)
                throw new IOException("SOCKS version");
            boolean offered = false;
            for (byte method : read(in, in.readUnsignedByte())) offered |= method == 2;
            out.write(new byte[] {5, (byte) (offered ? 2 : 255)});
            if (!offered)
                throw new IOException("Authentication required");

            if (in.readUnsignedByte() != 1)
                throw new IOException("Auth version");
            byte[] user = read(in, in.readUnsignedByte());
            byte[] password = read(in, in.readUnsignedByte());
            boolean ok = Arrays.equals(USER, user) && Arrays.equals(PASS, password);
            out.write(new byte[] {1, (byte) (ok ? 0 : 1)});
            if (!ok)
                throw new IOException("Auth rejected");

            // SOCKS5 CONNECT, reserved zero, IPv4 only.
            boolean allowed = Arrays.equals(read(in, 4), new byte[] {5, 1, 0, 1})
                    && Arrays.equals(read(in, 4), DEST) && in.readUnsignedShort() == 18083;
            int port = port();
            out.write(new byte[] {5, (byte) (allowed ? 0 : 2), 0, 1, 127, 0, 0, 1,
                    (byte) (port >>> 8), (byte) port});
            if (!allowed)
                throw new IOException("Target rejected");
            byte[] hello = read(in, 16);
            if (!bulk) {
                out.write(hello);
            } else {
                byte[] block = new byte[65536];
                new java.util.Random(310).nextBytes(block);
                long t = System.nanoTime();
                for (int i = 0; i < 4800; i++) {
                    block[0] = (byte) (i >> 8);
                    block[1] = (byte) i;
                    long delay;
                    while ((delay = t + (i + 1) * 12500000L - System.nanoTime()) > 0) {
                        java.util.concurrent.locks.LockSupport.parkNanos(delay);
                    }
                    out.write(block);
                }
            }
            out.flush();
            socket.shutdownOutput();
            replies.incrementAndGet();
            if (in.read() != -1)
                throw new IOException("Trailing data");
        } catch (IOException e) {
            if (!listener.isClosed())
                errors.incrementAndGet();
        } finally {
            dispose(socket);
            synchronized (clients) {
                clients.remove(socket);
            }
        }
    }

    private static void dispose(Closeable object) {
        try {
            object.close();
        } catch (IOException ignored) {
        }
    }

    @Override
    public void close() {
        synchronized (clients) {
            dispose(listener);
            for (Socket socket : clients) dispose(socket);
            clients.clear();
            pool.shutdownNow();
        }
        try {
            pool.awaitTermination(3, TimeUnit.SECONDS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }
}
