package dev.pcauto;

import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.SocketTimeoutException;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.json.JSONObject;

/**
 * Finds PCs running PCAuto.exe on the local network.
 *
 * The desktop app broadcasts {@code PCAUTO1 {"t":"hello",...}} every few
 * seconds on UDP 8766 and answers a {@code PCAUTO1 DISCOVER} probe straight
 * away, so the phone never needs a typed IP address.
 */
public final class Discovery {

    public static final int PORT = 8766;
    private static final String MAGIC = "PCAUTO1";

    public interface Listener {
        void onFound(List<JSONObject> devices);

        void onError(String message);
    }

    private Discovery() {
    }

    /** Blocking scan - call it from a worker thread. */
    public static List<JSONObject> scan(int timeoutMs) {
        Map<String, JSONObject> found = new LinkedHashMap<>();
        DatagramSocket socket = null;
        try {
            socket = new DatagramSocket();
            socket.setBroadcast(true);
            socket.setSoTimeout(300);
            byte[] probe = (MAGIC + " DISCOVER").getBytes("UTF-8");
            socket.send(new DatagramPacket(probe, probe.length,
                    InetAddress.getByName("255.255.255.255"), PORT));

            long deadline = System.currentTimeMillis() + timeoutMs;
            byte[] buffer = new byte[2048];
            while (System.currentTimeMillis() < deadline) {
                try {
                    DatagramPacket packet = new DatagramPacket(buffer, buffer.length);
                    socket.receive(packet);
                    String text = new String(packet.getData(), 0, packet.getLength(), "UTF-8");
                    if (!text.startsWith(MAGIC)) {
                        continue;
                    }
                    JSONObject body = new JSONObject(text.substring(MAGIC.length()).trim());
                    String key = body.optString("device_id", packet.getAddress().getHostAddress());
                    if (!body.has("ip")) {
                        body.put("ip", packet.getAddress().getHostAddress());
                    }
                    found.put(key, body);
                } catch (SocketTimeoutException ignored) {
                    // keep listening until the deadline
                }
            }
        } catch (Exception e) {
            // No network permission or no broadcast route: return what we have.
        } finally {
            if (socket != null) {
                socket.close();
            }
        }
        return new ArrayList<>(found.values());
    }
}
