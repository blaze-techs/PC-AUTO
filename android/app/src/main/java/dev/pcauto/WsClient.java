package dev.pcauto;

import android.util.Base64;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.nio.charset.Charset;
import java.security.SecureRandom;

import javax.net.ssl.SSLSocketFactory;

/**
 * Minimal RFC 6455 WebSocket client.
 *
 * The Android framework has no WebSocket implementation and PC Auto ships
 * without AndroidX/OkHttp, so the ~250 lines here replace a 1.5 MB dependency.
 * Supports text, binary, ping/pong and close frames; PC Auto never fragments.
 */
public final class WsClient {

    public interface Listener {
        void onOpen();

        void onText(String text);

        void onBinary(byte[] data);

        void onClosed(String reason);
    }

    private static final Charset UTF8 = Charset.forName("UTF-8");
    private static final int OP_TEXT = 0x1;
    private static final int OP_BINARY = 0x2;
    private static final int OP_CLOSE = 0x8;
    private static final int OP_PING = 0x9;
    private static final int OP_PONG = 0xA;

    private Socket socket;
    private InputStream input;
    private OutputStream output;
    private Listener listener;
    private volatile boolean open;
    private final Object writeLock = new Object();
    private final SecureRandom random = new SecureRandom();

    public boolean isOpen() {
        return open;
    }

    public void connect(String host, int port, String path, boolean tls, Listener listener) throws IOException {
        this.listener = listener;
        Socket plain = tls ? SSLSocketFactory.getDefault().createSocket() : new Socket();
        plain.connect(new InetSocketAddress(host, port), 10000);
        plain.setTcpNoDelay(true);
        socket = plain;
        input = plain.getInputStream();
        output = plain.getOutputStream();
        handshake(host, port, path);
        open = true;
        Thread reader = new Thread(new Runnable() {
            @Override
            public void run() {
                readLoop();
            }
        }, "pcauto-ws");
        reader.setDaemon(true);
        reader.start();
    }

    private void handshake(String host, int port, String path) throws IOException {
        byte[] nonce = new byte[16];
        random.nextBytes(nonce);
        String key = Base64.encodeToString(nonce, Base64.NO_WRAP);
        String hostHeader = host + ((port == 80 || port == 443) ? "" : ":" + port);
        String request = "GET " + path + " HTTP/1.1\r\n"
                + "Host: " + hostHeader + "\r\n"
                + "Upgrade: websocket\r\n"
                + "Connection: Upgrade\r\n"
                + "Sec-WebSocket-Key: " + key + "\r\n"
                + "Sec-WebSocket-Version: 13\r\n"
                + "User-Agent: PCAuto-Android/1.0\r\n\r\n";
        output.write(request.getBytes(UTF8));
        output.flush();
        String status = readLine();
        if (status == null || !status.contains("101")) {
            throw new IOException("handshake rejected: " + status);
        }
        while (true) {
            String line = readLine();
            if (line == null || line.isEmpty()) {
                break;
            }
        }
    }

    private String readLine() throws IOException {
        ByteArrayOutputStream buffer = new ByteArrayOutputStream();
        int b;
        while ((b = input.read()) >= 0) {
            if (b == '\n') {
                break;
            }
            if (b != '\r') {
                buffer.write(b);
            }
            if (buffer.size() > 8192) {
                throw new IOException("header line too long");
            }
        }
        if (b < 0 && buffer.size() == 0) {
            return null;
        }
        return new String(buffer.toByteArray(), UTF8);
    }

    private void readLoop() {
        String reason = "connection closed";
        try {
            while (open) {
                int b0 = input.read();
                if (b0 < 0) {
                    break;
                }
                int b1 = input.read();
                if (b1 < 0) {
                    break;
                }
                int opcode = b0 & 0x0F;
                boolean masked = (b1 & 0x80) != 0;
                long length = b1 & 0x7F;
                if (length == 126) {
                    length = ((long) readByte() << 8) | readByte();
                } else if (length == 127) {
                    length = 0;
                    for (int i = 0; i < 8; i++) {
                        length = (length << 8) | readByte();
                    }
                }
                byte[] mask = null;
                if (masked) {
                    mask = new byte[4];
                    readFully(mask, 4);
                }
                byte[] payload = new byte[(int) Math.min(length, 8 * 1024 * 1024)];
                readFully(payload, payload.length);
                if (mask != null) {
                    for (int i = 0; i < payload.length; i++) {
                        payload[i] = (byte) (payload[i] ^ mask[i % 4]);
                    }
                }
                if (opcode == OP_CLOSE) {
                    reason = "closed by PC";
                    break;
                }
                if (opcode == OP_PING) {
                    sendFrame(OP_PONG, payload);
                    continue;
                }
                if (opcode == OP_PONG) {
                    continue;
                }
                if (opcode == OP_TEXT) {
                    listener.onText(new String(payload, UTF8));
                } else if (opcode == OP_BINARY) {
                    listener.onBinary(payload);
                }
            }
        } catch (IOException e) {
            reason = e.getMessage() == null ? e.toString() : e.getMessage();
        } finally {
            open = false;
            listener.onClosed(reason);
            closeQuietly();
        }
    }

    private int readByte() throws IOException {
        int value = input.read();
        if (value < 0) {
            throw new IOException("unexpected end of stream");
        }
        return value;
    }

    private void readFully(byte[] target, int length) throws IOException {
        int offset = 0;
        while (offset < length) {
            int read = input.read(target, offset, length - offset);
            if (read < 0) {
                throw new IOException("unexpected end of stream");
            }
            offset += read;
        }
    }

    public void sendText(String text) {
        sendFrame(OP_TEXT, text.getBytes(UTF8));
    }

    public void sendBinary(byte[] data) {
        sendFrame(OP_BINARY, data);
    }

    private void sendFrame(int opcode, byte[] payload) {
        if (output == null) {
            return;
        }
        try {
            ByteArrayOutputStream frame = new ByteArrayOutputStream(payload.length + 14);
            frame.write(0x80 | opcode);
            int length = payload.length;
            if (length < 126) {
                frame.write(0x80 | length);
            } else if (length < 65536) {
                frame.write(0x80 | 126);
                frame.write((length >> 8) & 0xFF);
                frame.write(length & 0xFF);
            } else {
                frame.write(0x80 | 127);
                for (int shift = 56; shift >= 0; shift -= 8) {
                    frame.write((int) (((long) length >> shift) & 0xFF));
                }
            }
            byte[] mask = new byte[4];
            random.nextBytes(mask);
            frame.write(mask, 0, 4);
            byte[] masked = new byte[length];
            for (int i = 0; i < length; i++) {
                masked[i] = (byte) (payload[i] ^ mask[i % 4]);
            }
            synchronized (writeLock) {
                output.write(frame.toByteArray());
                output.write(masked);
                output.flush();
            }
        } catch (IOException ignored) {
            open = false;
        }
    }

    public void close() {
        open = false;
        if (output != null) {
            sendFrame(OP_CLOSE, new byte[]{0x03, (byte) 0xE8});
        }
        closeQuietly();
    }

    private void closeQuietly() {
        try {
            if (socket != null) {
                socket.close();
            }
        } catch (IOException ignored) {
        }
        socket = null;
        input = null;
        output = null;
    }
}
