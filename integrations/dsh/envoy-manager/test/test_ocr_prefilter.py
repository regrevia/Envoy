"""Unit checks for the Phase 2 blank-frame prefilter and mask hash.

Run with:  python test/test_ocr_prefilter.py
"""
import os
import sys
import tempfile
import unittest

import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "douyin"))
import ocr_subtitle as ocr  # noqa: E402


class PrefilterTest(unittest.TestCase):
    def test_blank_frame_is_blank_and_text_frame_is_not(self):
        with tempfile.TemporaryDirectory() as d:
            blank_path = os.path.join(d, "blank.png")
            cv2.imwrite(blank_path, np.zeros((136, 960, 3), dtype=np.uint8))
            blank, feat = ocr._is_blank_frame(blank_path)
            self.assertTrue(blank, feat)
            self.assertIsNotNone(feat)

            text_path = os.path.join(d, "text.png")
            img = np.zeros((136, 960, 3), dtype=np.uint8)
            cv2.putText(img, "SUBTITLE TEST 123", (50, 100),
                        cv2.FONT_HERSHEY_SIMPLEX, 2.0, (255, 255, 255), 6, cv2.LINE_AA)
            cv2.imwrite(text_path, img)
            not_blank, _feat2 = ocr._is_blank_frame(text_path)
            self.assertFalse(not_blank)

    def test_mask_hash_shape_and_change_detection(self):
        with tempfile.TemporaryDirectory() as d:
            p1 = os.path.join(d, "a.png")
            p2 = os.path.join(d, "b.png")
            img = np.zeros((136, 960, 3), dtype=np.uint8)
            cv2.putText(img, "SUBTITLE TEST 123", (50, 100),
                        cv2.FONT_HERSHEY_SIMPLEX, 2.0, (255, 255, 255), 6, cv2.LINE_AA)
            cv2.imwrite(p1, img)
            cv2.imwrite(p2, img)
            h1 = ocr._mask_hash(p1)
            h2 = ocr._mask_hash(p2)
            self.assertEqual(len(h1), 64 * 16)
            self.assertEqual(ocr._hamming(h1, h2), 0)

            p3 = os.path.join(d, "c.png")
            img3 = np.zeros((136, 960, 3), dtype=np.uint8)
            cv2.putText(img3, "DIFFERENT WORDS 456", (50, 100),
                        cv2.FONT_HERSHEY_SIMPLEX, 2.0, (255, 255, 255), 6, cv2.LINE_AA)
            cv2.imwrite(p3, img3)
            h3 = ocr._mask_hash(p3)
            self.assertGreater(ocr._hamming(h1, h3), ocr.MASK_HAMMING_MAX)

    def test_missing_image_is_not_blank(self):
        r = ocr._is_blank_frame(r"Z:\definitely-missing\frame.png")
        self.assertEqual(r, (False, None))
        self.assertIsNone(ocr._mask_hash(r"Z:\definitely-missing\frame.png"))


if __name__ == "__main__":
    unittest.main()
