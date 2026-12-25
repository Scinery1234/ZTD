import { ManageBillingButton } from './AccountPage';
import React, { useState, useEffect } from 'react';
import { useAuth } from '../context/AuthContext';
import { api } from '../api';
import { asArray } from '../utils/arrays';
import { mergeTiersFromApi } from '../constants/tiers';
import './PricingPage.css';

const TIER_ORDER = ['free', 'pro', 'premium'];

function PricingPage({ onBack, chosenPlan }) {
  const { user, subscription } = useAuth();
  const [tiers, setTiers] = useState({});
  const [loading, setLoading] = useState(true);
  const [checkoutLoading, setCheckoutLoading] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    api
      .getTiers()
      .then((data) => setTiers(mergeTiersFromApi(data)))
      .catch(() => {
        setTiers(mergeTiersFromApi(null));
        setError('Could not reach the server for live pricing. Showing default plans.');
      })
      .finally(() => setLoading(false));
  }, []);

  const handleUpgrade = async (tier) => {
    if (tier === 'free') return;
    setCheckoutLoading(tier);
    setError('');
    try {
      const { url } = await api.createCheckoutSession(tier);
      window.location.href = url;
    } catch (err) {
      if (err.status === 503) {
        setError('Payment processing is not yet configured. Please contact the administrator.');
      } else {
        setError(err.message || 'Failed to start checkout. Please try again.');
      }
    } finally {
      setCheckoutLoading('');
    }
  };

  const currentTier = subscription?.tier || user?.tier || 'free';

  // The plan picked on the home page before signing up.
  const chosen = chosenPlan && currentTier === 'free' ? chosenPlan : null;

  if (loading) {
    return (
      <div className="pricing-page">
        <div className="pricing-loading">Loading pricing...</div>
      </div>
    );
  }

  return (
    <div className="pricing-page">
      <div className="pricing-header">
        <button className="pricing-back" onClick={onBack}>
          ← Back to Tasks
        </button>
        <h1>{chosen ? `One step to ${tiers[chosen]?.name}` : 'Choose Your Plan'}</h1>
        <p>{chosen ? 'Your account is ready. Continue to payment, or go back and use happen for free.' : 'Upgrade anytime. Cancel anytime.'}</p>
      </div>

      {error && <div className="pricing-error">{error}</div>}

      <div className="pricing-grid">
        {(chosen ? [chosen, ...TIER_ORDER.filter((t) => t !== chosen)] : TIER_ORDER).map((tierKey) => {
          const tier = tiers[tierKey];
          if (!tier) return null;
          const isCurrent = currentTier === tierKey;
          const isPopular = tierKey === (chosen || 'pro');

          return (
            <div key={tierKey} className={`pricing-card ${isPopular ? 'popular' : ''} ${isCurrent ? 'current' : ''}`}>
              {isPopular && <div className="popular-badge">{chosen ? 'Your choice' : 'Most Popular'}</div>}
              {isCurrent && <div className="current-badge">Your Plan</div>}

              <div className="tier-name">{tier.name}</div>
              <div className="tier-price">
                {tier.price === 0 ? (
                  <span className="price-amount">Free</span>
                ) : (
                  <>
                    <span className="price-currency">A$</span>
                    <span className="price-amount">{tier.price}</span>
                    <span className="price-period"> a month</span>
                  </>
                )}
              </div>

              <ul className="tier-features">
                {asArray(tier.features).map((feature, i) => (
                  <li key={i}>
                    <span className="feature-check">✓</span> {feature}
                  </li>
                ))}
              </ul>

              <button
                className={`tier-btn ${tierKey} ${isCurrent ? 'current-btn' : ''}`}
                onClick={() => handleUpgrade(tierKey)}
                disabled={isCurrent || tierKey === 'free' || checkoutLoading === tierKey}
              >
                {checkoutLoading === tierKey
                  ? 'Redirecting...'
                  : isCurrent
                  ? 'Current Plan'
                  : tierKey === 'free'
                  ? 'Free Forever'
                  : chosen === tierKey
                  ? 'Continue to payment'
                  : `Upgrade to ${tier.name}`}
              </button>
            </div>
          );
        })}
      </div>

      <div className="pricing-footer">
        <p>Prices are in Australian dollars. Pro and Premium come with a 14-day money-back guarantee. Voice add-ons and extra voice minutes aren't covered by it. Payments are processed securely by Stripe.</p>
        {currentTier !== 'free' && subscription?.has_subscription && (
          <p className="manage-sub">
            To update your card, see invoices or cancel:{' '}
            <ManageBillingButton className="manage-sub-btn" />
          </p>
        )}
      </div>
    </div>
  );
}

export default PricingPage;
