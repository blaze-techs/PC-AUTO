package android.util;

public class Base64 {
    public static final int NO_WRAP = 2;
    public static final int DEFAULT = 0;

    public static byte[] decode(String input, int flags) {
        return java.util.Base64.getMimeDecoder().decode(input);
    }

    public static String encodeToString(byte[] data, int flags) {
        return (flags & NO_WRAP) != 0
                ? java.util.Base64.getEncoder().encodeToString(data)
                : java.util.Base64.getMimeEncoder().encodeToString(data);
    }
}
