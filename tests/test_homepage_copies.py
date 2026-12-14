"""
The home page exists twice: homepage/index.html (served by the API service)
and frontend/public/homepage.html (built into the frontend service that
serves www.madehappen.com). A fix made to one copy only never reaches the
live site, so keep them identical.

    python -m pytest tests/test_homepage_copies.py
"""
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class HomepageCopiesTests(unittest.TestCase):
    def test_both_copies_match(self):
        with open(os.path.join(ROOT, 'homepage', 'index.html'), encoding='utf-8') as a, \
             open(os.path.join(ROOT, 'frontend', 'public', 'homepage.html'), encoding='utf-8') as b:
            self.assertTrue(a.read() == b.read(),
                            'homepage/index.html and frontend/public/homepage.html differ: '
                            'copy your change to both')


if __name__ == '__main__':
    unittest.main()
