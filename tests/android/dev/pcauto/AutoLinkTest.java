package dev.pcauto;

/** Checks the pairing decisions the APK makes, without a device. */
public class AutoLinkTest {
    static int failures = 0;

    static void check(String what, boolean ok) {
        System.out.println((ok ? "PASS " : "FAIL ") + what);
        if (!ok) {
            failures++;
        }
    }

    public static void main(String[] args) {
        check("IP + 6 digits pairs by itself",
                AutoLink.shouldPair("192.168.1.20:8765", "481920", "", false, false));
        check("5 digits waits",
                !AutoLink.shouldPair("192.168.1.20:8765", "48192", "", false, false));
        check("no address waits", !AutoLink.shouldPair("  ", "481920", "", false, false));
        check("no code waits", !AutoLink.shouldPair("192.168.1.20:8765", "", "", false, false));
        check("already connected does not pair again",
                !AutoLink.shouldPair("192.168.1.20:8765", "481920", "", true, false));
        check("a held token does not pair again",
                !AutoLink.shouldPair("192.168.1.20:8765", "481920", "tok", false, false));
        check("a pending attempt does not stack",
                !AutoLink.shouldPair("192.168.1.20:8765", "481920", "", false, true));
        check("nulls are tolerated", !AutoLink.shouldPair(null, null, null, false, false));
        check("padded input still pairs",
                AutoLink.shouldPair(" 192.168.1.20:8765 ", " 481920 ", "", false, false));

        check("revoked token re-pairs with the saved code",
                AutoLink.shouldRePair(false, false, "481920"));
        check("a socket that opened is not re-paired",
                !AutoLink.shouldRePair(true, false, "481920"));
        check("no second attempt after one re-pair",
                !AutoLink.shouldRePair(false, true, "481920"));
        check("nothing to re-pair without a saved code",
                !AutoLink.shouldRePair(false, false, "  "));

        System.out.println(failures == 0 ? "ALL CHECKS PASSED" : failures + " CHECK(S) FAILED");
        System.exit(failures == 0 ? 0 : 1);
    }
}
