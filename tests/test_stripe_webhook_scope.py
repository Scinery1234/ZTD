"""
The Stripe account is shared with other sites, so the webhook also gets their
checkouts. Only a checkout made for the user's own Stripe customer may change
a madeHappen plan.

    python -m pytest tests/test_stripe_webhook_scope.py
"""
import os
import tempfile
import unittest
from unittest import mock

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix='.db')
os.close(_DB_FD)
os.environ.setdefault('DATABASE_URL', f'sqlite:///{_DB_PATH}')
os.environ.setdefault('JWT_SECRET_KEY', 'test-secret')

from backend.app import app, db, limiter, User  # noqa: E402
import backend.app as appmod  # noqa: E402

limiter.enabled = False


class WebhookScopeTest(unittest.TestCase):
    def setUp(self):
        app.config['TESTING'] = True
        self.client = app.test_client()
        with app.app_context():
            db.drop_all()
            db.create_all()
            u = User(email='a@example.com', name='A', password_hash='x', stripe_customer_id='cus_mine')
            db.session.add(u)
            db.session.commit()
            self.user_id = u.id

    def hook(self, session):
        event = {'type': 'checkout.session.completed', 'data': {'object': session}}
        with mock.patch.object(appmod.stripe, 'api_key', 'sk_test'), \
                mock.patch.object(appmod.stripe.Webhook, 'construct_event', return_value=event):
            return self.client.post('/api/stripe/webhook', data=b'{}', headers={'Stripe-Signature': 'x'})

    def tier(self):
        with app.app_context():
            return db.session.get(User, self.user_id).tier

    def test_own_checkout_upgrades(self):
        res = self.hook({'id': 'cs_1', 'customer': 'cus_mine', 'subscription': 'sub_1',
                         'metadata': {'user_id': str(self.user_id), 'tier': 'pro'}})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.tier(), 'pro')

    def test_other_sites_checkout_is_ignored(self):
        res = self.hook({'id': 'cs_2', 'customer': 'cus_someone_else', 'subscription': 'sub_2',
                         'metadata': {'user_id': str(self.user_id), 'tier': 'premium'}})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.tier(), 'free')

    def test_checkout_without_metadata_is_ignored(self):
        res = self.hook({'id': 'cs_3', 'customer': 'cus_mine', 'metadata': {}})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.tier(), 'free')

    def test_unknown_tier_is_ignored(self):
        self.hook({'id': 'cs_4', 'customer': 'cus_mine',
                   'metadata': {'user_id': str(self.user_id), 'tier': 'gold'}})
        self.assertEqual(self.tier(), 'free')


if __name__ == '__main__':
    unittest.main()
