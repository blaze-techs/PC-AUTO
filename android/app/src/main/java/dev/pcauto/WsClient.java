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
 * without AndroidX/OkHttp, so the ~300 lines here replace a 1.5 MB dependency.
 * Fragmented messages are reassembled, and the reader thread swallows every
 * throwable: an uncaught exception there used to kill the whole app.
 */
public final class WsClient {

    public interface Listener {
        void onOpen();

        void onText(String text);

        void onBinary(byte[] data);

        void onClosed(String reason);
    }

    private static final Charset UTF8 = Charset.forName("UTF-8");
    private static final int OP_CONT = 0x0;
    private static final int OP_TEXT = 0x1;
    private static final int OP_BINARY = 0x2;
    private static final int OP_CLOSE = 0x8;
    private static final int OP_PING = 0x9;
    private static final int OP_PONG = 0xA;
    private static final int MAX_MESSAGE = 16 * 1024 * 1024;

    private volatile Socket socket;
    private volatile InputStream input;
    private volatile OutputStream output;
    private volatile Listener listener;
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
        InputStream in = plain.getInputStream();
        OutputStream out = plain.getOutputStream();
        input = in;
        output = out;
        handshake(in, out, host, port, path);
        open = true;
        Thread reader = new Thread(new Runnable() {
            @Override
            public void run() {
                readLoop();
            }
        }, "pcauto-ws");
        reader.setDaemon(true);
        reader.start();
        if (listener != null) {
            try {
                listener.onOpen();
            } catch (Throwable ignored) {
            }
        }
    }

    private void handshake(InputStream in, OutputStream out, String host, int port, String path)
            throws IOException {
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
                + "User-Agent: PCAuto-Android/1.2\r\n\r\n";
        out.write(request.getBytes(UTF8));
        out.flush();
        String status = readLine(in);
        if (status == null || !status.contains("101")) {
            throw new IOException("handshake rejected: " + status);
        }
        while (true) {
            String line = readLine(in);
            if (line == null || line.isEmpty()) {
                break;
            }
        }
    }

    private String readLine(InputStream in) throws IOException {
        ByteArrayOutputStream buffer = new ByteArrayOutputStream();
        int b = -1;
        while ((b = in.read()) >= 0) {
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
        InputStream in = input;
        try {
            ByteArrayOutputStream fragments = null;
            int fragmentOpcode = 0;
            while (open && in != null) {
                int b0 = in.read();
                if (b0 < 0) {
                    reason = "PC closed the connection";
                    break;
                }
                int b1 = in.read();
                if (b1 < 0) {
                    reason = "PC closed the connection";
                    break;
                }
                boolean fin = (b0 & 0x80) != 0;
                int opcode = b0 & 0x0F;
                boolean masked = (b1 & 0x80) != 0;
                long length = b1 & 0x7F;
                if (length == 126) {
                    length = ((long) readByte(in) << 8) | readByte(in);
                } else if (length == 127) {
                    length = 0;
                    for (int i = 0; i < 8; i++) {
                        length = (length << 8) | readByte(in);
                    }
                }
                if (length < 0 || length > MAX_MESSAGE) {
                    reason = "frame too large (" + length + " bytes)";
                    break;
                }
                byte[] mask = null;
                if (masked) {
                    mask = new byte[4];
                    readFully(in, mask, 4);
                }
                byte[] payload = new byte[(int) length];
                readFully(in, payload, payload.length);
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
                if (opcode == OP_TEXT || opcode == OP_BINARY) {
                    if (!fin) {
                        fragments = new ByteArrayOutputStream(Math.max(64, payload.length * 2));
                        fragmentOpcode = opcode;
                        fragments.write(payload);
                        continue;
                    }
                    deliver(opcode, payload);
                    continue;
                }
                if (opcode == OP_CONT && fragments != null) {
                    fragments.write(payload);
                    if (fin) {
                        byte[] whole = fragments.toByteArray();
                        fragments = null;
                        deliver(fragmentOpcode, whole);
                    }
                }
            }
        } catch (IOException e) {
            reason = e.getMessage() == null ? e.toString() : e.getMessage();
        } catch (Throwable t) {
            reason = "reader error: " + t;
        } finally {
            open = false;
            closeQuietly();
            Listener current = listener;
            if (current != null) {
                try {
                    current.onClosed(reason);
                } catch (Throwable ignored) {
                }
            }
        }
    }

    private void deliver(int opcode, byte[] payload) {
        Listener current = listener;
        if (current == null) {
            return;
        }
        try {
            if (opcode == OP_TEXT) {
                current.onText(new String(payload, UTF8));
            } else {
                current.onBinary(payload);
            }
        } catch (Throwable ignored) {
            // A listener bug must not take the connection (or the app) down.
        }
    }

    private int readByte(InputStream in) throws IOException {
        int value = in.read();
        if (value < 0) {
            throw new IOException("unexpected end of stream");
        }
        return value;
    }

    private void readFully(InputStream in, byte[] target, int length) throws IOException {
        int offset = 0;
        while (offset < length) {
            int read = in.read(target, offset, length - offset);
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
        OutputStream out = output;
        if (out == null) {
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
                out.write(frame.toByteArray());
                out.write(masked);
                out.flush();
            }
        } catch (Throwable ignored) {
            open = false;
        }
    }

    public void close() {
        open = false;
        sendFrame(OP_CLOSE, new byte[]{0x03, (byte) 0xE8});
        closeQuietly();
    }

    private void closeQuietly() {
        Socket current = socket;
        socket = null;
        input = null;
        output = null;
        try {
            if (current != null) {
                current.close();
            }
        } catch (IOException ignored) {
        }
    }
}
