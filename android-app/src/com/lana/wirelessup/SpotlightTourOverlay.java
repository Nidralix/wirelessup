package com.lana.wirelessup;

import android.app.Activity;
import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.PorterDuff;
import android.graphics.PorterDuffXfermode;
import android.graphics.RectF;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.ViewTreeObserver;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.util.ArrayList;
import java.util.List;

/**
 * Native Interactive Spotlight Walkthrough (Coachmark Tour) overlay:
 * - Dimmed scrim with transparent rounded cutout around active target
 * - Double glow emerald border (#34D399)
 * - Dynamic 90-degree orthogonal elbow connector arrow + anchor dot
 * - Dark floating popover card with Step X / N badge, pill progress dots, Skip / Back / Next(Done)
 * - Auto-switches Android tab and auto-expands collapsed > accordion, awaiting double view.post()
 *   so layout bounds settle before measuring & drawing (QC #5)
 *
 * NOTE: Zero anonymous inner classes and zero private inner classes (JDK 26 + d8 R8 safety).
 */
public final class SpotlightTourOverlay extends FrameLayout {
    private static final int C_SCRIM = 0xBD060608;
    private static final int C_CARD = Color.parseColor("#141418");
    private static final int C_BTN = Color.parseColor("#1C1C22");
    private static final int C_BORDER = Color.parseColor("#26262E");
    private static final int C_TEXT = Color.parseColor("#ECECEF");
    private static final int C_MUTED = Color.parseColor("#8B8B96");
    private static final int C_PRIMARY = Color.parseColor("#F4F4F6");
    private static final int C_BG = Color.parseColor("#0E0E10");
    private static final int C_OK = Color.parseColor("#34D399");
    private static final int C_OK_HALO = 0x4534D399;
    private static final int C_OK_BADGE_BG = 0x2234D399;
    private static final int C_OK_STROKE = 0x6634D399;
    private static final int C_DOT_OFF = Color.parseColor("#3F3F46");

    static final class TourStep {
        final View target;
        final ScrollView scrollContainer;
        final Runnable beforeShow;
        final String title;
        final String description;
        final String tourType;

        TourStep(View target, ScrollView scrollContainer, Runnable beforeShow, String title, String description, String tourType) {
            this.target = target;
            this.scrollContainer = scrollContainer;
            this.beforeShow = beforeShow;
            this.title = title;
            this.description = description;
            this.tourType = tourType;
        }
    }

    static final class TourLabels {
        final String stepPrefix;
        final String skip;
        final String back;
        final String next;
        final String done;

        TourLabels(String stepPrefix, String skip, String back, String next, String done) {
            this.stepPrefix = stepPrefix;
            this.skip = skip;
            this.back = back;
            this.next = next;
            this.done = done;
        }
    }

    static final class SpotlightCanvasView extends View {
        private final Paint scrimPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint clearPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint glowOuterPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint glowInnerPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint elbowPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint anchorHaloPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint anchorDotPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint anchorRingPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final RectF spotRect = new RectF();
        private final RectF outerRect = new RectF();
        private final Path elbowPath = new Path();
        private final Path tipPath = new Path();
        private boolean hasSpot = false;
        private float anchorX = -100f;
        private float anchorY = -100f;
        private final float density;

        SpotlightCanvasView(Context ctx) {
            super(ctx);
            this.density = ctx.getResources().getDisplayMetrics().density;
            setLayerType(LAYER_TYPE_SOFTWARE, null);

            scrimPaint.setColor(C_SCRIM);
            scrimPaint.setStyle(Paint.Style.FILL);

            clearPaint.setXfermode(new PorterDuffXfermode(PorterDuff.Mode.CLEAR));

            glowOuterPaint.setColor(C_OK_HALO);
            glowOuterPaint.setStyle(Paint.Style.STROKE);
            glowOuterPaint.setStrokeWidth(dpF(6));

            glowInnerPaint.setColor(C_OK);
            glowInnerPaint.setStyle(Paint.Style.STROKE);
            glowInnerPaint.setStrokeWidth(dpF(2));

            elbowPaint.setColor(C_OK);
            elbowPaint.setStyle(Paint.Style.STROKE);
            elbowPaint.setStrokeWidth(dpF(2));
            elbowPaint.setStrokeCap(Paint.Cap.ROUND);
            elbowPaint.setStrokeJoin(Paint.Join.ROUND);

            anchorHaloPaint.setColor(C_OK_HALO);
            anchorHaloPaint.setStyle(Paint.Style.FILL);

            anchorDotPaint.setColor(C_OK);
            anchorDotPaint.setStyle(Paint.Style.FILL);

            anchorRingPaint.setColor(C_BG);
            anchorRingPaint.setStyle(Paint.Style.STROKE);
            anchorRingPaint.setStrokeWidth(dpF(1.5f));
        }

        private float dpF(float v) { return v * density; }

        void updateGeometry(RectF spot, float cardL, float cardT, float cardW, float cardH) {
            spotRect.set(spot);
            outerRect.set(spot.left - dpF(2), spot.top - dpF(2), spot.right + dpF(2), spot.bottom + dpF(2));
            hasSpot = spot.width() > 2f && spot.height() > 2f;

            elbowPath.reset();
            tipPath.reset();
            if (!hasSpot) {
                invalidate();
                return;
            }

            float cardR = cardL + cardW;
            float cardB = cardT + cardH;
            boolean isBelow = cardT >= spot.bottom - dpF(2);
            boolean isAbove = cardB <= spot.top + dpF(2);

            float ax, ay;
            String dir;
            if (isBelow || isAbove) {
                ay = isBelow ? spot.bottom : spot.top;
                dir = isBelow ? "up" : "down";
                float sySide = isBelow ? (cardT + Math.min(dpF(30), cardH * 0.3f)) : (cardB - Math.min(dpF(30), cardH * 0.3f));
                if (cardL - spot.left >= dpF(32)) {
                    float sx = cardL;
                    ax = clamp(spot.left + Math.min(spot.width() * 0.25f, (cardL - spot.left) * 0.55f), spot.left + dpF(14), cardL - dpF(16));
                    elbowPath.moveTo(sx, sySide);
                    elbowPath.lineTo(ax, sySide);
                    elbowPath.lineTo(ax, ay);
                } else if (spot.right - cardR >= dpF(20) || spot.centerX() > cardR + dpF(8)) {
                    float sx = cardR;
                    ax = clamp(spot.centerX(), cardR + dpF(14), spot.right - dpF(6));
                    elbowPath.moveTo(sx, sySide);
                    elbowPath.lineTo(ax, sySide);
                    elbowPath.lineTo(ax, ay);
                } else {
                    float sy = isBelow ? cardT : cardB;
                    float sx = clamp(cardL + cardW * 0.28f, cardL + dpF(18), cardR - dpF(18));
                    ax = clamp(spot.centerX() + (spot.width() > dpF(100) ? dpF(24) : 0f), spot.left + dpF(14), spot.right - dpF(14));
                    float midY = (sy + ay) * 0.5f;
                    elbowPath.moveTo(sx, sy);
                    elbowPath.lineTo(sx, midY);
                    elbowPath.lineTo(ax, midY);
                    elbowPath.lineTo(ax, ay);
                }
            } else {
                float sx = cardL;
                float sy = cardT + dpF(28);
                ax = clamp(spot.left + dpF(18), dpF(12), getWidth() - dpF(12));
                ay = clamp(spot.top + dpF(18), dpF(12), getHeight() - dpF(12));
                dir = ay < sy ? "up" : "down";
                elbowPath.moveTo(sx, sy);
                elbowPath.lineTo(ax, sy);
                elbowPath.lineTo(ax, ay);
            }

            anchorX = ax;
            anchorY = ay;
            float ts = dpF(5);
            float off = dpF(9);
            if ("up".equals(dir)) {
                tipPath.moveTo(ax - ts, ay + off + ts);
                tipPath.lineTo(ax, ay + off);
                tipPath.lineTo(ax + ts, ay + off + ts);
            } else {
                tipPath.moveTo(ax - ts, ay - off - ts);
                tipPath.lineTo(ax, ay - off);
                tipPath.lineTo(ax + ts, ay - off - ts);
            }
            invalidate();
        }

        private static float clamp(float v, float lo, float hi) {
            return Math.max(lo, Math.min(hi, v));
        }

        @Override
        protected void onDraw(Canvas canvas) {
            super.onDraw(canvas);
            canvas.drawRect(0, 0, getWidth(), getHeight(), scrimPaint);
            if (!hasSpot) return;
            float rad = dpF(10);
            canvas.drawRoundRect(spotRect, rad, rad, clearPaint);
            canvas.drawRoundRect(outerRect, dpF(12), dpF(12), glowOuterPaint);
            canvas.drawRoundRect(spotRect, rad, rad, glowInnerPaint);
            canvas.drawPath(elbowPath, elbowPaint);
            canvas.drawPath(tipPath, elbowPaint);
            canvas.drawCircle(anchorX, anchorY, dpF(8), anchorHaloPaint);
            canvas.drawCircle(anchorX, anchorY, dpF(4), anchorDotPaint);
            canvas.drawCircle(anchorX, anchorY, dpF(4), anchorRingPaint);
        }
    }

    private final Activity activity;
    private final List<TourStep> steps;
    private final TourLabels labels;
    private final Runnable onFinish;
    private final SpotlightCanvasView canvasView;
    private final LinearLayout cardView;
    private final TextView badgeTxt;
    private final LinearLayout dotsRow;
    private final TextView titleTxt;
    private final TextView descTxt;
    private final Button backBtn;
    private final Button nextBtn;
    private final ViewTreeObserver.OnGlobalLayoutListener layoutListener;
    private final ViewTreeObserver.OnScrollChangedListener scrollListener;
    private ScrollView boundScroll;
    private int index = 0;
    private int stepSeq = 0;
    private boolean dismissed = false;

    public static SpotlightTourOverlay start(
        Activity act,
        List<TourStep> allSteps,
        String tourType,
        TourLabels labels,
        Runnable onFinish
    ) {
        List<TourStep> active = new ArrayList<>();
        for (TourStep s : allSteps) {
            if (s != null && tourType.equals(s.tourType) && s.target != null && s.target.isAttachedToWindow()) {
                active.add(s);
            }
        }
        if (active.isEmpty()) {
            if (onFinish != null) onFinish.run();
            return null;
        }
        SpotlightTourOverlay overlay = new SpotlightTourOverlay(act, active, labels, onFinish);
        ViewGroup decor = (ViewGroup) act.getWindow().getDecorView();
        decor.addView(overlay, new LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT));
        overlay.showStep(0, 1);
        return overlay;
    }

    private SpotlightTourOverlay(
        Activity act,
        List<TourStep> steps,
        TourLabels labels,
        Runnable onFinish
    ) {
        super(act);
        this.activity = act;
        this.steps = steps;
        this.labels = labels;
        this.onFinish = onFinish;

        setClickable(true);
        setFocusable(true);
        setFocusableInTouchMode(true);

        canvasView = new SpotlightCanvasView(act);
        addView(canvasView, new LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT));

        cardView = new LinearLayout(act);
        cardView.setOrientation(LinearLayout.VERTICAL);
        GradientDrawable cardBg = new GradientDrawable();
        cardBg.setColor(C_CARD);
        cardBg.setStroke(dp(1), C_OK_STROKE);
        cardBg.setCornerRadius(dp(12));
        cardView.setBackground(cardBg);
        cardView.setPadding(dp(15), dp(14), dp(15), dp(12));
        cardView.setElevation(dp(12));

        LinearLayout head = new LinearLayout(act);
        head.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout.LayoutParams hlp = new LinearLayout.LayoutParams(-1, -2);
        hlp.bottomMargin = dp(10);
        head.setLayoutParams(hlp);

        badgeTxt = new TextView(act);
        badgeTxt.setTextColor(C_OK);
        badgeTxt.setTextSize(11);
        badgeTxt.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        GradientDrawable bBg = new GradientDrawable();
        bBg.setColor(C_OK_BADGE_BG);
        bBg.setStroke(dp(1), C_OK_STROKE);
        bBg.setCornerRadius(dp(99));
        badgeTxt.setBackground(bBg);
        badgeTxt.setPadding(dp(9), dp(3), dp(9), dp(3));
        head.addView(badgeTxt);

        View spacer = new View(act);
        spacer.setLayoutParams(new LinearLayout.LayoutParams(0, 1, 1f));
        head.addView(spacer);

        dotsRow = new LinearLayout(act);
        dotsRow.setGravity(Gravity.CENTER_VERTICAL);
        head.addView(dotsRow);
        cardView.addView(head);

        titleTxt = new TextView(act);
        titleTxt.setTextColor(C_TEXT);
        titleTxt.setTextSize(15);
        titleTxt.setTypeface(null, Typeface.BOLD);
        titleTxt.setPadding(0, 0, 0, dp(5));
        cardView.addView(titleTxt);

        descTxt = new TextView(act);
        descTxt.setTextColor(C_MUTED);
        descTxt.setTextSize(13);
        descTxt.setLineSpacing(dp(2), 1.0f);
        descTxt.setPadding(0, 0, 0, dp(12));
        cardView.addView(descTxt);

        View div = new View(act);
        div.setBackgroundColor(C_BORDER);
        LinearLayout.LayoutParams dlp = new LinearLayout.LayoutParams(-1, dp(1));
        dlp.bottomMargin = dp(10);
        div.setLayoutParams(dlp);
        cardView.addView(div);

        LinearLayout foot = new LinearLayout(act);
        foot.setGravity(Gravity.CENTER_VERTICAL);

        TextView skipTv = new TextView(act);
        skipTv.setText(labels.skip);
        skipTv.setTextColor(C_MUTED);
        skipTv.setTextSize(12);
        skipTv.setPadding(dp(2), dp(6), dp(8), dp(6));
        skipTv.setOnClickListener(v -> finish(true));
        foot.addView(skipTv);

        View fSpacer = new View(act);
        fSpacer.setLayoutParams(new LinearLayout.LayoutParams(0, 1, 1f));
        foot.addView(fSpacer);

        backBtn = makeCardBtn(labels.back, false, v -> step(-1));
        LinearLayout.LayoutParams blp = new LinearLayout.LayoutParams(-2, -2);
        blp.rightMargin = dp(6);
        backBtn.setLayoutParams(blp);
        foot.addView(backBtn);

        nextBtn = makeCardBtn(labels.next, true, v -> step(1));
        foot.addView(nextBtn);
        cardView.addView(foot);

        int maxCardW = Math.min(dp(320), act.getResources().getDisplayMetrics().widthPixels - dp(24));
        addView(cardView, new LayoutParams(maxCardW, LayoutParams.WRAP_CONTENT));

        layoutListener = this::reposition;
        scrollListener = this::reposition;
    }

    private void bindScroll(ScrollView sv) {
        if (boundScroll == sv) return;
        if (boundScroll != null && boundScroll.getViewTreeObserver().isAlive()) {
            boundScroll.getViewTreeObserver().removeOnGlobalLayoutListener(layoutListener);
            boundScroll.getViewTreeObserver().removeOnScrollChangedListener(scrollListener);
        }
        boundScroll = sv;
        if (boundScroll != null && boundScroll.getViewTreeObserver().isAlive()) {
            boundScroll.getViewTreeObserver().addOnGlobalLayoutListener(layoutListener);
            boundScroll.getViewTreeObserver().addOnScrollChangedListener(scrollListener);
        }
    }

    private Button makeCardBtn(String text, boolean primary, OnClickListener onClick) {
        Button b = new Button(activity);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(12);
        b.setTextColor(primary ? C_BG : C_TEXT);
        b.setTypeface(null, primary ? Typeface.BOLD : Typeface.NORMAL);
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(primary ? C_PRIMARY : C_BTN);
        bg.setStroke(dp(1), primary ? C_PRIMARY : C_BORDER);
        bg.setCornerRadius(dp(7));
        b.setBackground(bg);
        b.setPadding(dp(12), dp(6), dp(12), dp(6));
        b.setMinHeight(dp(34));
        b.setMinimumHeight(dp(34));
        b.setMinWidth(dp(64));
        b.setMinimumWidth(dp(64));
        b.setOnClickListener(onClick);
        return b;
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    public boolean isShowing() {
        return !dismissed && getParent() != null;
    }

    public void step(int delta) {
        if (dismissed) return;
        int nextIdx = index + delta;
        if (nextIdx >= steps.size()) {
            finish(true);
            return;
        }
        if (nextIdx < 0) return;
        showStep(nextIdx, delta >= 0 ? 1 : -1);
    }

    public void finish(boolean notify) {
        if (dismissed) return;
        dismissed = true;
        stepSeq++;
        bindScroll(null);
        if (getParent() instanceof ViewGroup) {
            ((ViewGroup) getParent()).removeView(this);
        }
        if (notify && onFinish != null) onFinish.run();
    }

    private void showStep(int startIdx, int dir) {
        int i = startIdx;
        while (i >= 0 && i < steps.size() && (steps.get(i).target == null || !steps.get(i).target.isAttachedToWindow())) {
            i += (dir >= 0 ? 1 : -1);
        }
        if (i < 0 || i >= steps.size()) {
            finish(true);
            return;
        }
        index = i;
        int mySeq = ++stepSeq;
        TourStep s = steps.get(index);
        if (s.beforeShow != null) s.beforeShow.run();
        bindScroll(s.scrollContainer);

        badgeTxt.setText(labels.stepPrefix + " " + (index + 1) + " / " + steps.size());
        titleTxt.setText(s.title);
        descTxt.setText(s.description);
        backBtn.setEnabled(index > 0);
        backBtn.setAlpha(index > 0 ? 1f : 0.45f);
        nextBtn.setText(index == steps.size() - 1 ? labels.done : labels.next);
        renderDots();

        // Double view.post() guarantees tab switch & accordion expansion finish layout before measuring (QC #5)
        s.target.post(() -> s.target.post(() -> {
            if (dismissed || mySeq != stepSeq) return;
            scrollTargetIntoView(s.scrollContainer, s.target);
            reposition();
            postDelayed(() -> { if (!dismissed && mySeq == stepSeq) reposition(); }, 180);
            postDelayed(() -> { if (!dismissed && mySeq == stepSeq) reposition(); }, 340);
        }));
    }

    private void renderDots() {
        dotsRow.removeAllViews();
        for (int i = 0; i < steps.size(); i++) {
            View dot = new View(activity);
            boolean active = i == index;
            GradientDrawable gd = new GradientDrawable();
            gd.setColor(active ? C_OK : C_DOT_OFF);
            gd.setCornerRadius(dp(99));
            dot.setBackground(gd);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(dp(active ? 18 : 6), dp(6));
            if (i > 0) lp.leftMargin = dp(5);
            dot.setLayoutParams(lp);
            dotsRow.addView(dot);
        }
    }

    private void scrollTargetIntoView(ScrollView sv, View target) {
        if (sv == null || target == null) return;
        int[] tLoc = new int[2];
        int[] sLoc = new int[2];
        target.getLocationInWindow(tLoc);
        sv.getLocationInWindow(sLoc);
        int sh = sv.getHeight();
        int relTop = tLoc[1] - sLoc[1];
        int relBottom = relTop + target.getHeight();
        if (relTop < dp(48) || relBottom > sh - dp(120)) {
            int desiredY = Math.max(0, sv.getScrollY() + relTop - sh / 5);
            sv.smoothScrollTo(0, desiredY);
        }
    }

    private void reposition() {
        if (dismissed || index < 0 || index >= steps.size()) return;
        View target = steps.get(index).target;
        if (target == null || !target.isAttachedToWindow() || target.getVisibility() != View.VISIBLE) {
            showStep(index + 1, 1);
            return;
        }
        int vw = getWidth();
        int vh = getHeight();
        if (vw <= 0 || vh <= 0) return;

        int[] overlayLoc = new int[2];
        int[] targetLoc = new int[2];
        getLocationInWindow(overlayLoc);
        target.getLocationInWindow(targetLoc);

        float pad = dp(6);
        float margin = dp(12);
        float safeTop = dp(32);
        float safeBottom = dp(24);
        float gap = dp(28);

        float sl = Math.max(dp(4), (targetLoc[0] - overlayLoc[0]) - pad);
        float st = Math.max(dp(4), (targetLoc[1] - overlayLoc[1]) - pad);
        float sr = Math.min(vw - dp(4), (targetLoc[0] - overlayLoc[0]) + target.getWidth() + pad);
        float sb = Math.min(vh - dp(4), (targetLoc[1] - overlayLoc[1]) + target.getHeight() + pad);
        RectF spot = new RectF(sl, st, Math.max(sl + dp(16), sr), Math.max(st + dp(16), sb));

        int maxW = Math.min(dp(320), vw - dp(24));
        cardView.measure(
            MeasureSpec.makeMeasureSpec(maxW, MeasureSpec.AT_MOST),
            MeasureSpec.makeMeasureSpec(vh - dp(48), MeasureSpec.AT_MOST)
        );
        float pw = Math.max(dp(240), cardView.getMeasuredWidth());
        float ph = Math.max(dp(130), cardView.getMeasuredHeight());

        float cardY;
        boolean fitsBelow = (spot.bottom + gap + ph + safeBottom) <= vh;
        boolean fitsAbove = (spot.top - gap - ph - safeTop) >= 0;
        if (fitsBelow) {
            cardY = spot.bottom + gap;
        } else if (fitsAbove) {
            cardY = spot.top - gap - ph;
        } else if ((vh - spot.bottom) >= spot.top) {
            cardY = Math.max(safeTop, Math.min(vh - ph - safeBottom, spot.bottom + gap));
        } else {
            cardY = Math.max(safeTop, Math.min(vh - ph - safeBottom, spot.top - gap - ph));
        }

        float cardX;
        if (spot.width() < dp(90) && spot.centerX() > vw * 0.55f) {
            cardX = Math.max(margin, Math.min(vw - pw - margin, spot.left - pw - dp(18)));
        } else {
            cardX = Math.max(margin, Math.min(vw - pw - margin, spot.right - pw));
        }

        cardView.setX(cardX);
        cardView.setY(cardY);
        canvasView.updateGeometry(spot, cardX, cardY, pw, ph);
    }
}
