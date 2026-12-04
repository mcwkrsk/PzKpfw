import unittest
from unittest import mock

from is2_re import app


class LauncherTests(unittest.TestCase):
    def test_missing_qt_is_offered_before_falling_back_to_classic(self):
        with mock.patch.object(app, "qt_available", return_value=False), \
             mock.patch.object(app, "offer_qt_install", return_value=False) as offer, \
             mock.patch("is2_re.gui.main", return_value=0) as classic:
            self.assertEqual(app.main(["x.is2"]), 0)
        offer.assert_called_once()
        classic.assert_called_once_with(["x.is2"])

    def test_classic_flag_skips_the_offer(self):
        with mock.patch.object(app, "offer_qt_install") as offer, \
             mock.patch("is2_re.gui.main", return_value=0) as classic:
            app.main(["--classic"])
        offer.assert_not_called()
        classic.assert_called_once_with([])


if __name__ == "__main__":
    unittest.main()
