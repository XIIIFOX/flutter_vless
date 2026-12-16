"""Use one diagnostic client for both arms. Leave the loopback server and TUN unchanged."""

LIB = "libxrayfin.so"
SHA = "585498e3566cc25e6d0d044f84af3c0f7fe71f56fdce6dd68f5e1700f879a1c8"
ARMS = ("off", "on")


def prepare(path, arm):
    if arm not in ARMS:
        raise ValueError("Unknown FIN arm")
    text = path.read_text()
    changes = [
        ('new ProcessBuilder(exe, "run",', '''new ProcessBuilder(
                "client".equals(role) ? new File(new File(exe).getParentFile(), "libxrayfin.so").getPath() : exe,
                "run",'''),
        ("Process process = new ProcessBuilder(args).directory(dir).start();", '''
        ProcessBuilder command = new ProcessBuilder(args).directory(dir);
        command.environment().remove("FLUTTER_VLESS_FIXTURE_SOCKS_FIN");
        if ("client".equals(role))
            command.environment().put("FLUTTER_VLESS_FIXTURE_SOCKS_FIN", "%s");
        Process process = command.start();''' % int(arm == "on")),
        ('receipt.put("xray_ws", true)', '''int success = 0, failure = 0;
        try (BufferedReader in = new BufferedReader(new FileReader(new File(dir, "client.log")))) {
            for (String line; (line = in.readLine()) != null;) {
                if ("FV_FIXTURE_FIN=ok".equals(line)) success++;
                else if (line.startsWith("FV_FIXTURE_FIN=")) failure++;
            }
        }
        receipt.put("fin_mode", "fin-%s").put("fin_ok", success).put("fin_errors", failure);
        receipt.put("xray_ws", true)''' % arm)]
    for anchor, replacement in changes:
        if text.count(anchor) != 1:
            raise ValueError("Unexpected client launch or recording code")
        text = text.replace(anchor, replacement)
    path.write_text(text)


def verify_dex(dex, arm):
    for marker in (b"FLUTTER_VLESS_FIXTURE_SOCKS_FIN", b"libxrayfin.so", b"fin_mode", b"fin_ok",
                   b"fin_errors", b"FV_FIXTURE_FIN=ok"):
        if (marker in dex) != bool(arm):
            raise ValueError("Unmatched FIN APK")
    if [v for v in ARMS if ("fin-"+v).encode() in dex] != ([arm] if arm else []):
        raise ValueError("Unexpected FIN arm")


def audit(receipt, trial):
    if not any(k in receipt for k in ("fin_mode", "fin_ok", "fin_errors", "fin_client_sha256")):
        return
    arm = receipt.get("fin_mode")
    if (arm not in ("fin-on", "fin-off") or len(SHA) != 64 or receipt.get("fin_client_sha256") != SHA or
            trial.get("tcp_client_control") not in ("client-pool32", "client-uplink2") or
            any(type(receipt.get(k)) is not int or receipt[k] < 0 for k in ("fin_ok", "fin_errors"))):
        raise ValueError("Invalid FIN counters or unpaired client")
    trial.update(fin_mode=arm, fin_ok=receipt["fin_ok"], fin_errors=receipt["fin_errors"],
                 fin_client_sha256=SHA)
    if receipt["fin_errors"] or receipt["fin_ok"] != (600 if arm == "fin-on" else 0):
        trial["passed"] = False
