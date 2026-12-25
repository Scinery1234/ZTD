import GoogleButton, { googleErrorMessage } from '../components/GoogleButton';
import React, { useState } from 'react';
import PasswordField from '../components/PasswordField';
import { isNative } from '../native';
import { getPlanChoice, setPlanChoice, planLabel } from '../utils/planChoice';
import { useAuth } from '../context/AuthContext';
import { useTheme } from '../hooks/useTheme';
import './AuthPages.css';

function RegisterPage({ onSwitch, onGuest }) {
  const { register } = useAuth();
  const { theme, toggleTheme } = useTheme();
  const [form, setForm] = useState({ name: '', email: '', password: '' });
  const [plan, setPlan] = useState(() => (isNative() ? null : getPlanChoice()));
  const [error, setError] = useState('');
  const [info, setInfo] = useState('');
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    setInfo('');

    const name = form.name.trim();
    const email = form.email.trim();
    const password = form.password;

    if (!name) {
      setError('Name is required.');
      return;
    }
    if (!email) {
      setError('Email is required.');
      return;
    }
    if (!/^\S+@\S+\.\S+$/.test(email)) {
      setError('Please enter a valid email address.');
      return;
    }

    if (!password) {
      setError('Password is required.');
      return;
    }
    if (password.length < 8) {
      setError('Password must be at least 8 characters.');
      return;
    }

    setLoading(true);
    setInfo('Creating your account…');
    try {
      await Promise.race([
        register(name, email, password),
        new Promise((_, reject) =>
          setTimeout(() => reject(new Error('Registration timed out. Please try again.')), 20000)
        ),
      ]);
      setInfo('Account created! Redirecting…');
    } catch (err) {
      setError(err.message || 'Registration failed. Please try again.');
      setInfo('');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="auth-page">
      <button className="auth-theme-btn" onClick={toggleTheme} title="Toggle theme">
        {theme === 'light' ? '🌙' : '☀️'}
      </button>
      <div className="auth-card">
        <div className="auth-header">
          <h1 className="auth-logo">happen</h1>
          <p className="auth-tagline">make it happen</p>
        </div>

        <h2 className="auth-title">Create your account</h2>
        {plan ? (
          <div className="auth-plan">
            <strong>{planLabel(plan)}</strong>
            <p>Next, you’ll confirm the plan and pay on Stripe’s secure page. Cancel any time. 14-day money-back guarantee.</p>
            <button type="button" className="auth-link" onClick={() => { setPlanChoice(null); setPlan(null); }}>
              Start with the free plan instead
            </button>
          </div>
        ) : (
          <>
            <p className="auth-subtitle">Free to start. No card needed.</p>
            {/* Near the top, so a phone shows it without scrolling. */}
            <button type="button" className="auth-guest-btn auth-guest-btn--first" onClick={onGuest}>
              Try it first, no account
            </button>
          </>
        )}

        {(error || googleErrorMessage()) && <div className="auth-error">{error || googleErrorMessage()}</div>}
        {info && !error && <div className="auth-info">{info}</div>}

        <GoogleButton next="/app" label="Sign up with Google" />

        <form onSubmit={handleSubmit} className="auth-form" noValidate>
          <div className="auth-field">
            <label htmlFor="reg-name">Name</label>
            <input
              id="reg-name"
              autoComplete="name"
              type="text"
              value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })}
              placeholder="Your name"
              required
              autoFocus
            />
          </div>

          <div className="auth-field">
            <label htmlFor="reg-email">Email</label>
            <input
              id="reg-email"
              autoComplete="email"
              type="email"
              value={form.email}
              onChange={(e) => setForm({ ...form, email: e.target.value })}
              placeholder="you@example.com"
              required
            />
          </div>

          <PasswordField
            id="reg-password"
            value={form.password}
            onChange={(e) => setForm({ ...form, password: e.target.value })}
            placeholder="At least 8 characters"
            autoComplete="new-password"
          />

          <button type="submit" className="auth-btn" disabled={loading}>
            {loading ? 'Creating account...' : (plan ? 'Create account and continue' : 'Create free account')}
          </button>
        </form>

        <p className="auth-switch">
          Already have an account?{' '}
          <button type="button" className="auth-link" onClick={() => onSwitch('login')}>
            Sign in
          </button>
        </p>

        <p className="auth-legal">
          By creating an account you agree to our{' '}
          <a href="/terms.html" target="_blank" rel="noopener noreferrer">Terms</a>
          {' '}and{' '}
          <a href="/privacy.html" target="_blank" rel="noopener noreferrer">Privacy Policy</a>.
        </p>

      </div>
    </div>
  );
}

export default RegisterPage;
