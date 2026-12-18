"""
Which websites may call the API. A single stray character in FRONTEND_URL
(a trailing slash, www. vs bare) used to lock the live site out of its own
API ("Cannot reach the server ... Failed to fetch").

    python -m pytest tests/test_cors_origins.py
"""
import os
import tempfile
import unittest

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix='.db')
os.close(_DB_FD)
os.environ.setdefault('DATABASE_URL', f'sqlite:///{_DB_PATH}')
os.environ.setdefault('JWT_SECRET_KEY', 'test-secret')

from backend.app import _allowed_origins, _origin_variants  # noqa: E402


class OriginTests(unittest.TestCase):
    def test_unset_allows_any(self):
        self.assertEqual(_allowed_origins(None), '*')
        self.assertEqual(_allowed_origins('  ', ''), '*')

    def test_trailing_slash_and_path_ignored(self):
        self.assertEqual(_origin_variants('https://madehappen.com/'),
                         ['https://madehappen.com', 'https://www.madehappen.com'])
        self.assertEqual(_origin_variants('https://madehappen.com/app#x')[0], 'https://madehappen.com')

    def test_www_and_bare_both_allowed(self):
        o = _allowed_origins('https://www.madehappen.com')
        self.assertIn('https://www.madehappen.com', o)
        self.assertIn('https://madehappen.com', o)

    def test_missing_scheme_quotes_and_case(self):
        self.assertEqual(_origin_variants('"MadeHappen.com"')[0], 'https://madehappen.com')

    def test_subdomain_not_given_www(self):
        self.assertEqual(_origin_variants('https://web-production-x.up.railway.app'),
                         ['https://web-production-x.up.railway.app'])

    def test_extra_origins_and_native_shells(self):
        o = _allowed_origins('https://madehappen.com', 'https://ztd.vercel.app, https://other.example')
        for want in ('https://ztd.vercel.app', 'https://other.example', 'capacitor://localhost'):
            self.assertIn(want, o)

    def test_android_shell_origin_allowed(self):
        # Capacitor on Android serves the app from https://localhost; missing it
        # means every API call from the Android app fails CORS in production.
        o = _allowed_origins('https://www.madehappen.com')
        self.assertIn('https://localhost', o)


if __name__ == '__main__':
    unittest.main()
