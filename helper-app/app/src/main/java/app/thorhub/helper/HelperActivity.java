package app.thorhub.helper;

import android.app.Activity;
import android.os.Bundle;
import android.util.TypedValue;
import android.view.Gravity;
import android.widget.TextView;

/** The one screen: says the helper is on. Opening it once also lets Android deliver the boot message to it. */
public class HelperActivity extends Activity {
    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        KeepWireless.switchOn(this);
        TextView text = new TextView(this);
        int pad = (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, 24, getResources().getDisplayMetrics());
        text.setPadding(pad, pad, pad, pad);
        text.setGravity(Gravity.START);
        text.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
        text.setText("Thor Hub's helper is on.\n\n"
                + "Text sent from Thor Hub on the PC lands on the clipboard, in any language, "
                + "and Wireless debugging switches itself back on after a restart.\n\n"
                + "There's nothing else to do here: you can close this.");
        setContentView(text);
    }
}
