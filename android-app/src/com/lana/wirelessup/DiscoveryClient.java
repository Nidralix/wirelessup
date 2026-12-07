package com.lana.wirelessup;

import android.content.Context;
import android.net.DhcpInfo;
import android.net.wifi.WifiManager;
import org.json.JSONObject;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Enumeration;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

public final class DiscoveryClient {
    public static final int PORT = 48585;
    private static final byte[] MAGIC = "WIRELESSUP_DISCOVER".getBytes(StandardCharsets.UTF_8);

    public static final class Peer {
        public final String name;
        public final String ip;
        public final int port;
        public final String version;

        public Peer(String name, String ip, int port, String version) {
            this.name = name;
            this.ip = ip;
            this.port = port;
            this.version = version;
        }

        public String baseUrl() {
            return "http://" + ip + ":" + port;
        }
    }

    public static List<Peer> scan(Context ctx, int timeoutMs) {
        Map<String, Peer> found = new LinkedHashMap<>();
        // 1. Instant USB Tunnel probe (adb reverse tcp:8080 -> 127.0.0.1:8080)
        try {
            java.net.HttpURLConnection c = (java.net.HttpURLConnection) new java.net.URL("http://127.0.0.1:8080/api/health").openConnection();
            c.setConnectTimeout(300);
            c.setReadTimeout(300);
            if (c.getResponseCode() == 200) {
                found.put("127.0.0.1:8080", new Peer("USB Cable (Fast)", "127.0.0.1", 8080, ""));
            }
            c.disconnect();
        } catch (Exception ignored) {}

        WifiManager wm = (WifiManager) ctx.getApplicationContext().getSystemService(Context.WIFI_SERVICE);
        WifiManager.MulticastLock lock = null;
        try {
            if (wm != null) {
                lock = wm.createMulticastLock("WirelessUP-Discover");
                lock.setReferenceCounted(false);
                lock.acquire();
            }
            try (DatagramSocket sock = new DatagramSocket()) {
                sock.setBroadcast(true);
                sock.setSoTimeout(350);

                Set<InetAddress> targets = collectBroadcastTargets(wm);
                for (InetAddress t : targets) {
                    try {
                        sock.send(new DatagramPacket(MAGIC, MAGIC.length, t, PORT));
                    } catch (Exception ignored) {}
                }

                long deadline = System.currentTimeMillis() + timeoutMs;
                byte[] buf = new byte[4096];
                while (System.currentTimeMillis() < deadline) {
                    try {
                        DatagramPacket pkt = new DatagramPacket(buf, buf.length);
                        sock.receive(pkt);
                        String raw = new String(pkt.getData(), 0, pkt.getLength(), StandardCharsets.UTF_8);
                        JSONObject j = new JSONObject(raw);
                        if (!"WirelessUP".equals(j.optString("app"))) continue;
                        String ip = pkt.getAddress().getHostAddress();
                        if (ip == null || ip.startsWith("127.")) ip = j.optString("ip", "");
                        int port = j.optInt("port", 8080);
                        String name = j.optString("name", ip);
                        String ver = j.optString("version", "");
                        if (!ip.isEmpty()) {
                            found.put(ip + ":" + port, new Peer(name, ip, port, ver));
                        }
                    } catch (java.net.SocketTimeoutException ignored) {
                    } catch (Exception ignored) {}
                }
            }
        } catch (Exception ignored) {
        } finally {
            if (lock != null && lock.isHeld()) lock.release();
        }
        return new ArrayList<>(found.values());
    }

    private static Set<InetAddress> collectBroadcastTargets(WifiManager wm) {
        Set<InetAddress> targets = new LinkedHashSet<>();
        try {
            targets.add(InetAddress.getByName("255.255.255.255"));
        } catch (Exception ignored) {}
        InetAddress wifiBcast = wifiBroadcast(wm);
        if (wifiBcast != null) targets.add(wifiBcast);
        // Also probe every active non-loopback interface broadcast so Phone Hotspot AP mode works.
        try {
            Enumeration<NetworkInterface> ifaces = NetworkInterface.getNetworkInterfaces();
            while (ifaces != null && ifaces.hasMoreElements()) {
                NetworkInterface nif = ifaces.nextElement();
                if (!nif.isUp() || nif.isLoopback()) continue;
                for (InterfaceAddress ia : nif.getInterfaceAddresses()) {
                    InetAddress b = ia.getBroadcast();
                    if (b != null) targets.add(b);
                }
            }
        } catch (Exception ignored) {}
        return targets;
    }

    private static InetAddress wifiBroadcast(WifiManager wm) {
        if (wm == null) return null;
        try {
            DhcpInfo d = wm.getDhcpInfo();
            if (d == null || d.ipAddress == 0) return null;
            int b = (d.ipAddress & d.netmask) | ~d.netmask;
            byte[] quads = new byte[] {
                (byte) (b & 0xFF), (byte) ((b >> 8) & 0xFF),
                (byte) ((b >> 16) & 0xFF), (byte) ((b >> 24) & 0xFF)
            };
            return InetAddress.getByAddress(quads);
        } catch (Exception e) {
            return null;
        }
    }
}
