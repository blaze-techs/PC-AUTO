package dev.pcauto;

/**
 * Pairing decisions, free of Android types so a plain JVM test can check them.
 */
final class AutoLink {
    private AutoLink() {
    }

    /** True when the address and a complete code are enough to pair without a button. */
    static boolean shouldPair(String address, String code, String token, boolean open, boolean busy) {
        if (open || busy || (token != null && !token.isEmpty())) {
            return false;
        }
        return address != null && !address.trim().isEmpty()
                && code != null && code.trim().length() >= 6;
    }

    /** True when a socket closed before it ever opened: the stored token was revoked. */
    static boolean shouldRePair(boolean openedOnce, boolean alreadyRePaired, String savedCode) {
        return !openedOnce && !alreadyRePaired && savedCode != null && !savedCode.trim().isEmpty();
    }
}
