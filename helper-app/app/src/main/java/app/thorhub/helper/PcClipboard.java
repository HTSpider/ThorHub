package app.thorhub.helper;

import android.content.BroadcastReceiver;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.util.Base64;

import java.nio.charset.StandardCharsets;

/** Thor Hub on the PC puts text on the Thor's clipboard through this, over adb:
 *  am broadcast -n app.thorhub.helper/.PcClipboard --es b64 <the text in base64>
 *  Only adb can send it (the manifest asks the sender for DUMP, which the shell has and apps don't). */
public class PcClipboard extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        String b64 = intent.getStringExtra("b64");
        if (b64 == null) {
            setResultCode(0);
            return;
        }
        try {
            String text = new String(Base64.decode(b64, Base64.DEFAULT), StandardCharsets.UTF_8);
            ClipboardManager clipboard = (ClipboardManager) context.getSystemService(Context.CLIPBOARD_SERVICE);
            clipboard.setPrimaryClip(ClipData.newPlainText("From PC", text));
            setResultCode(1);
            setResultData("copied " + text.length());
        } catch (RuntimeException e) {
            setResultCode(0);
            setResultData(String.valueOf(e.getMessage()));
        }
    }
}
