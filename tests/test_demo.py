import os
import unittest
from unittest.mock import patch

import build_demo
import dashboard


class DemoTests(unittest.TestCase):
    def test_optional_contact(self):
        with patch.dict(os.environ, CONTACT_PHONE="+994000000000"):
            self.assertIn('href="tel:+994000000000"', build_demo.render(dashboard.footer))
        with patch.dict(os.environ, CONTACT_PHONE='"><script>'):
            self.assertNotIn("tel:", build_demo.render(dashboard.footer))

    def test_public_preview(self):
        with patch.dict(os.environ, CONTACT_PHONE="+994000000000"):
            page = build_demo.build()
        self.assertNotIn("+994000000000", page)
        self.assertIn("Nasos 3", page)
        self.assertEqual(page.count("<details"), 10)
        self.assertIn("Növbə brifinqi", page)
        self.assertNotIn("<!--WEEK-->", page)
