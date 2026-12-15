package test.vless.tuple;

import android.os.SystemClock;
import android.system.Os;
import android.system.OsConstants;
import java.io.BufferedReader;
import java.io.File;
import java.io.FileReader;
import java.io.FileWriter;
import java.io.IOException;
import java.io.InputStreamReader;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicLong;
import org.json.JSONArray;
import org.json.JSONObject;

/** Two isolated Xray processes. Both ends are restricted to the same loopback fixture. */
final class XrayChain implements AutoCloseable {
    private static final String LOOP = "127.0.0.1";
    private static final String WS = "\"streamSettings\":{\"network\":\"ws\","
            + "\"security\":\"none\",\"wsSettings\":{\"path\":\"/tuple\"}}";
    private static final String AUTH = "{\"user\":\"fixture\",\"pass\":\"ephemeral\"}";
    private final File dir;
    private final String exe;
    private final List<Child> children = new ArrayList<>();
    private final ScheduledExecutorService clock = Executors.newSingleThreadScheduledExecutor();
    private final JSONArray windows = new JSONArray();
    private volatile Exception sampleError;
    final AtomicLong delivered = new AtomicLong();
    private int port;

    private XrayChain(File dir, String lib) {
        this.dir = dir;
        this.exe = lib + "/libxray.so";
    }

    static XrayChain open(File dir, String lib, int origin) throws Exception {
        XrayChain chain = new XrayChain(dir, lib);
        try {
            chain.configure(origin);
            return chain;
        } catch (Exception e) {
            chain.close();
            throw e;
        }
    }

    private void configure(int origin) throws Exception {
        String id = UUID.randomUUID().toString();
        int server;
        try (ServerSocket inbound = new ServerSocket(0, 1, InetAddress.getByName(LOOP));
                ServerSocket bridge = new ServerSocket(0, 1, InetAddress.getByName(LOOP))) {
            port = inbound.getLocalPort();
            server = bridge.getLocalPort();
        }
        // There is no direct outbound. LocalPeer also checks CONNECT, address and port.
        core("server", server,
                "\"protocol\":\"vless\",\"settings\":{\"decryption\":\"none\",\"clients\":[{\"id\":\""
                + id + "\"}]}," + WS,
                "\"protocol\":\"socks\",\"settings\":{\"servers\":[{\"address\":\"127.0.0.1\",\"port\":"
                + origin + ",\"users\":[" + AUTH + "]}]}");
        core("client", port,
                "\"protocol\":\"socks\",\"settings\":{\"auth\":\"password\",\"udp\":false,\"accounts\":["
                + AUTH + "]}",
                "\"protocol\":\"vless\",\"settings\":{\"vnext\":[{\"address\":\"127.0.0.1\",\"port\":"
                + server + ",\"users\":[{\"id\":\"" + id + "\",\"encryption\":\"none\"}]}]}," + WS);
    }

    int port() {
        return port;
    }

    private void core(String role, int listen, String inbound, String outbound) throws Exception {
        String config = "{\"log\":{\"loglevel\":\"error\"},\"inbounds\":[{\"listen\":\"127.0.0.1\",\"port\":"
                + listen + "," + inbound + "}],\"outbounds\":[{" + outbound + "}]}";
        File file = new File(dir, role + ".json");
        try (FileWriter out = new FileWriter(file)) {
            out.write(new JSONObject(config).toString());
        }
        Process process = launch(role, new ProcessBuilder(exe, "run", "-config", file.getPath()));
        long until = SystemClock.elapsedRealtime() + 5000;
        while (process.isAlive() && SystemClock.elapsedRealtime() < until) {
            try (Socket ready = new Socket(LOOP, listen)) {
                return;
            } catch (IOException e) {
                SystemClock.sleep(25);
            }
        }
        throw new IOException("Xray failed to listen: " + role);
    }

    Process launch(String role, ProcessBuilder builder) throws Exception {
        // exec preserves the shell PID. The app samples only these exact child processes.
        List<String> args = new ArrayList<>(builder.command());
        args.add(0, role + ".log");
        args.add(0, "echo $$; exec \"$@\" >\"$0\" 2>&1");
        args.add(0, "-c");
        args.add(0, "/system/bin/sh");
        Process process = new ProcessBuilder(args).directory(dir).start();
        try {
            process.getOutputStream().close();
            BufferedReader stream = new BufferedReader(new InputStreamReader(process.getInputStream()));
            int pid = Integer.parseInt(stream.readLine());
            children.add(new Child(role, process, pid, builder.command().get(0)));
            return process;
        } catch (Exception e) {
            process.destroy();
            throw e;
        }
    }

    private static final class Child {
        final String role;
        final Process process;
        final String root;
        final String exe;
        final long birth;

        Child(String role, Process process, int pid, String exe) throws IOException {
            this.role = role;
            this.process = process;
            this.root = "/proc/" + pid;
            this.exe = exe;
            this.birth = Long.parseLong(fields()[19]);
        }

        String[] fields() throws IOException {
            try (BufferedReader in = new BufferedReader(new FileReader(root + "/stat"))) {
                String stat = in.readLine();
                String[] fields = stat.substring(stat.lastIndexOf(") ") + 2).split(" ");
                if (Integer.parseInt(fields[1]) != android.os.Process.myPid() || !process.isAlive())
                    throw new IOException("Native process exited or changed owner");
                return fields;
            }
        }

        JSONObject counters() throws Exception {
            String[] fields = fields();
            if (Long.parseLong(fields[19]) != birth || !Os.readlink(root + "/exe").equals(exe))
                throw new IOException("Native process identity changed");
            return new JSONObject().put("ticks", Long.parseLong(fields[11]) + Long.parseLong(fields[12]))
                    .put("rss_pages", Long.parseLong(fields[21]));
        }
    }

    private void sample() throws Exception {
        long before = SystemClock.elapsedRealtimeNanos();
        JSONObject row = new JSONObject().put("verified_bytes", delivered.get());
        for (Child child : children) row.put(child.role, child.counters());
        long after = SystemClock.elapsedRealtimeNanos();
        windows.put(row.put("ns", before + (after - before) / 2).put("read_ns", after - before));
    }

    void start() throws Exception {
        if (children.size() != 3) throw new IOException("Expected all three workers");
        sample();
        clock.scheduleAtFixedRate(() -> {
            try {
                sample();
            } catch (Exception e) {
                sampleError = e;
            }
        }, 1, 1, TimeUnit.SECONDS);
    }

    void finish(JSONObject receipt) throws Exception {
        clock.shutdown();
        if (!clock.awaitTermination(2, TimeUnit.SECONDS)) throw new IOException("Sampler stuck");
        if (sampleError != null) throw sampleError;
        sample();
        receipt.put("xray_ws", true)
                .put("ticks_hz", Os.sysconf(OsConstants._SC_CLK_TCK))
                .put("page_bytes", Os.sysconf(OsConstants._SC_PAGESIZE))
                .put("samples", windows);
    }

    @Override public void close() {
        clock.shutdownNow();
        for (Child child : children) child.process.destroy();
        for (Child child : children) {
            try {
                if (!child.process.waitFor(3, TimeUnit.SECONDS)) {
                    child.process.destroyForcibly();
                    child.process.waitFor(3, TimeUnit.SECONDS);
                }
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        }
        for (String role : new String[]{"server", "client"}) {
            new File(dir, role + ".json").delete();
        }
    }
}
