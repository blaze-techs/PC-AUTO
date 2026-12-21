package dev.pcauto;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.Charset;

/** REST helpers: pairing and file upload (multipart) with plain HttpURLConnection. */
public final class Api {

    private static final Charset UTF8 = Charset.forName("UTF-8");

    private Api() {
    }

    public static JSONObject pair(String baseUrl, String code, String client) throws IOException, JSONException {
        JSONObject body = new JSONObject();
        body.put("code", code);
        body.put("client", client);
        return postJson(baseUrl + "/api/pair", null, body.toString());
    }

    public static JSONObject postJson(String url, String token, String json) throws IOException, JSONException {
        HttpURLConnection connection = (HttpURLConnection) new URL(url).openConnection();
        connection.setRequestMethod("POST");
        connection.setConnectTimeout(10000);
        connection.setReadTimeout(30000);
        connection.setDoOutput(true);
        connection.setRequestProperty("Content-Type", "application/json");
        if (token != null) {
            connection.setRequestProperty("Authorization", "Bearer " + token);
        }
        OutputStream out = connection.getOutputStream();
        out.write(json.getBytes(UTF8));
        out.close();
        return readJson(connection);
    }

    public static JSONObject upload(String baseUrl, String token, String filename, String mime,
                                    byte[] data) throws IOException, JSONException {
        return postFile(baseUrl + "/api/upload", token, filename, mime, data);
    }

    /** Upload a Virtual Controller .vcd (or .json) gamepad profile. */
    public static JSONObject uploadProfile(String baseUrl, String token, String filename,
                                           byte[] data) throws IOException, JSONException {
        return postFile(baseUrl + "/api/gamepad/profile", token, filename, "text/plain", data);
    }

    public static JSONObject postFile(String url, String token, String filename, String mime,
                                      byte[] data) throws IOException, JSONException {
        String boundary = "----pcauto" + System.currentTimeMillis();
        HttpURLConnection connection = (HttpURLConnection) new URL(url).openConnection();
        connection.setRequestMethod("POST");
        connection.setConnectTimeout(10000);
        connection.setReadTimeout(120000);
        connection.setDoOutput(true);
        connection.setRequestProperty("Content-Type", "multipart/form-data; boundary=" + boundary);
        connection.setRequestProperty("Authorization", "Bearer " + token);

        OutputStream out = connection.getOutputStream();
        String head = "--" + boundary + "\r\n"
                + "Content-Disposition: form-data; name=\"file\"; filename=\"" + filename + "\"\r\n"
                + "Content-Type: " + mime + "\r\n\r\n";
        out.write(head.getBytes(UTF8));
        out.write(data);
        out.write(("\r\n--" + boundary + "--\r\n").getBytes(UTF8));
        out.close();
        return readJson(connection);
    }

    public static JSONObject getJson(String url, String token) throws IOException, JSONException {
        HttpURLConnection connection = (HttpURLConnection) new URL(url).openConnection();
        connection.setRequestMethod("GET");
        connection.setConnectTimeout(10000);
        connection.setReadTimeout(20000);
        if (token != null) {
            connection.setRequestProperty("Authorization", "Bearer " + token);
        }
        return readJson(connection);
    }

    private static JSONObject readJson(HttpURLConnection connection) throws IOException, JSONException {
        int status = connection.getResponseCode();
        InputStream stream = status >= 400 ? connection.getErrorStream() : connection.getInputStream();
        String text = stream == null ? "" : readAll(stream);
        connection.disconnect();
        if (status >= 400) {
            String detail = text;
            try {
                detail = new JSONObject(text).optString("detail", text);
            } catch (JSONException ignored) {
            }
            throw new IOException("HTTP " + status + ": " + detail);
        }
        return new JSONObject(text.isEmpty() ? "{}" : text);
    }

    private static String readAll(InputStream stream) throws IOException {
        ByteArrayOutputStream buffer = new ByteArrayOutputStream();
        byte[] chunk = new byte[8192];
        int read;
        while ((read = stream.read(chunk)) > 0) {
            buffer.write(chunk, 0, read);
        }
        stream.close();
        return new String(buffer.toByteArray(), UTF8);
    }
}
