import ctypes
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import drop_ring


class TestDropRingLogic(unittest.TestCase):
    def test_hit_test_slice_quadrants_and_cancel_zones(self):
        # Center hole -> cancel
        self.assertEqual(drop_ring.hit_test_slice(0, 0), "cancel")
        self.assertEqual(drop_ring.hit_test_slice(10, 10), "cancel")
        # Outside ring -> cancel
        self.assertEqual(drop_ring.hit_test_slice(150, 0), "cancel")
        # 4 directional slices (screen coords: -y is up, +x is right, +y is down, -x is left)
        self.assertEqual(drop_ring.hit_test_slice(0, -70), "send")
        self.assertEqual(drop_ring.hit_test_slice(70, 0), "zip")
        self.assertEqual(drop_ring.hit_test_slice(0, 70), "shelf")
        self.assertEqual(drop_ring.hit_test_slice(-70, 0), "qr")

    def test_gesture_detector_ctrl_drag_and_late_modifier(self):
        det = drop_ring.GestureDetector(threshold_px=10, scope_filter=lambda x, y: True)

        # 1) Normal Ctrl+Drag in Explorer
        self.assertEqual(det.update(100, 100, True, True)[0], None)    # armed
        self.assertEqual(det.update(105, 102, True, True)[0], None)    # under threshold
        ev, ox, oy = det.update(120, 100, True, True)                  # past threshold
        self.assertEqual((ev, ox, oy), ("open", 120, 100))
        self.assertEqual(det.update(140, 100, True, True)[0], None)    # stays open
        self.assertEqual(det.update(140, 100, False, True)[0], "close")

        # 2) Late modifier (Filee behavior): start dragging first, then press Ctrl mid-drag
        self.assertEqual(det.update(200, 200, True, False)[0], None)   # drag started without Ctrl
        self.assertEqual(det.update(225, 200, True, False)[0], None)   # still no Ctrl
        ev2, _, _ = det.update(230, 200, True, True)                   # Ctrl pressed mid-drag
        self.assertEqual(ev2, "open")
        self.assertEqual(det.update(230, 200, True, True, esc_down=True)[0], "close")

    def test_gesture_detector_ignores_non_file_manager_and_paused(self):
        det = drop_ring.GestureDetector(threshold_px=10, scope_filter=lambda x, y: False)
        det.update(100, 100, True, True)
        self.assertEqual(det.update(140, 100, True, True)[0], None)

        det2 = drop_ring.GestureDetector(threshold_px=10, scope_filter=lambda x, y: True)
        det2.paused = True
        det2.update(100, 100, True, True)
        self.assertEqual(det2.update(140, 100, True, True)[0], None)

    def test_ring_anim_state_spring_open_hover_and_done_settle(self):
        import drop_ring_gfx

        anim = drop_ring_gfx.RingAnimState()
        anim.start_open(file_count=3)
        self.assertEqual(anim.file_count, 3)
        for _ in range(12):
            anim.step(0.016)
        self.assertAlmostEqual(anim.open_t, 1.0, places=2)
        self.assertGreater(drop_ring_gfx.ease_out_back(0.65), 1.0)
        self.assertAlmostEqual(drop_ring_gfx.ease_out_back(1.0), 1.0, places=4)

        anim.active_slice = "send"
        for _ in range(15):
            anim.step(0.016)
        self.assertGreater(anim.hover_t["send"], 0.9)
        self.assertLess(anim.hover_t["zip"], 0.05)

        anim.start_done("Terkirim")
        self.assertTrue(anim.is_done)
        for _ in range(50):
            anim.step(0.016)
        self.assertTrue(anim.done_finished)

    def test_ole_drop_target_vtable_builds_and_com_structures_valid(self):
        events = []
        target = drop_ring._OleDropTarget(
            on_enter=lambda paths, x, y: (events.append(("enter", paths)), 1)[1],
            on_over=lambda x, y: 1,
            on_leave=lambda: events.append(("leave",)),
            on_drop=lambda paths, x, y: (events.append(("drop", paths)), 1)[1],
        )
        self.assertTrue(target.com_ptr)
        self.assertEqual(ctypes.sizeof(drop_ring._STGMEDIUM), 24)

    def test_gesture_detector_zero_drag_double_tap_ctrl_and_mouse_shake_and_rclick(self):
        det = drop_ring.GestureDetector(threshold_px=8, scope_filter=lambda x, y: True)

        # 1) Plain lasso-select drag without Ctrl/shake/right-click must NOT open ring
        self.assertEqual(det.update(100, 100, True, False, now=1.0)[0], None)
        self.assertEqual(det.update(240, 260, True, False, now=1.2)[0], None)
        self.assertEqual(det.update(240, 260, False, False, now=1.3)[0], None)

        # 2) Double-tap Ctrl (no mouse button) triggers zero-drag 'open_selection'
        self.assertEqual(det.update(240, 260, False, True, now=2.00)[0], None)
        self.assertEqual(det.update(240, 260, False, False, now=2.08)[0], None)
        self.assertEqual(det.update(240, 260, False, True, now=2.20)[0], None)
        self.assertEqual(det.update(240, 260, False, False, now=2.26)[0], "open_selection")

        # 3) Right-click tap mid-drag triggers 1-hand 'open'
        det.reset()
        self.assertEqual(det.update(300, 300, True, False, now=3.0)[0], None)
        self.assertEqual(det.update(330, 300, True, False, now=3.05)[0], None)
        self.assertEqual(det.update(330, 300, True, False, rbutton_down=True, now=3.08)[0], "open")
        self.assertEqual(det.update(330, 300, False, False, now=3.2)[0], "close")

        # 4) Mouse shake (>=3 X reversals within 0.45s while dragging) triggers 'open'
        det.reset()
        self.assertEqual(det.update(400, 400, True, False, now=4.00)[0], None)
        self.assertEqual(det.update(430, 400, True, False, now=4.05)[0], None)
        self.assertEqual(det.update(395, 400, True, False, now=4.10)[0], None)
        self.assertEqual(det.update(435, 400, True, False, now=4.15)[0], None)
        ev, _, _ = det.update(390, 400, True, False, now=4.20)
        self.assertEqual(ev, "open")


if __name__ == "__main__":
    unittest.main()
