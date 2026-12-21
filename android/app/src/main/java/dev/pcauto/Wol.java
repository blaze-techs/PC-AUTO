package dev.pcauto;

import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;

/**
 * Wake-on-LAN from the phone.
 *
 * A sleeping PC runs no code, so nothing on the PC can receive the request: the
 * phone has to send the magic packet itself, which works whenever both are on
 * the same network (or the router forwards UDP 9).
 */
public final class Wol {

    private Wol() {
    }

    public static byte[] packet(String mac) {
        String cleaned = mac.replaceAll("[^0-9a-fA-F]", "");
        if (cleaned.length() != 12) {
            throw new IllegalArgumentException("not a MAC address: " + mac);
        }
        byte[] target = new byte[6];
        for (int i = 0; i < 6; i++) {
            target[i] = (byte) Integer.parseInt(cleaned.substring(i * 2, i * 2 + 2), 16);
        }
        byte[] payload = new byte[6 + 16 * 6];
        for (int i = 0; i < 6; i++) {
            payload[i] = (byte) 0xFF;
        }
        for (int repeat = 0; repeat < 16; repeat++) {
            System.arraycopy(target, 0, payload, 6 + repeat * 6, 6);
        }
        return payload;
    }

    /** Blocking send - call it from a worker thread. */
    public static void wake(String mac, String broadcast, int port, int repeat) throws Exception {
        byte[] payload = packet(mac);
        DatagramSocket socket = new DatagramSocket();
        try {
            socket.setBroadcast(true);
            InetAddress target = InetAddress.getByName(broadcast == null || broadcast.isEmpty()
                    ? "255.255.255.255" : broadcast);
            for (int i = 0; i < Math.max(1, repeat); i++) {
                socket.send(new DatagramPacket(payload, payload.length, target, port <= 0 ? 9 : port));
            }
        } finally {
            socket.close();
        }
    }
}
