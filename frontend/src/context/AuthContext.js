import React, { createContext, useContext, useState, useEffect, useCallback } from 'react';
import { api } from '../api';

const AuthContext = createContext(null);

const SUBSCRIPTION_FETCH_MS = 8000;

/** Stripe/slow network must not block login, register, or first paint. */
function loadSubscriptionRaced() {
  return Promise.race([
    api.getSubscription(),
    new Promise((_, reject) => {
      setTimeout(() => reject(new Error('subscription timeout')), SUBSCRIPTION_FETCH_MS);
    }),
  ]);
}

const USER_CACHE_KEY = 'mh_user';

function cachedUser() {
  try { return JSON.parse(localStorage.getItem(USER_CACHE_KEY) || 'null'); } catch { return null; }
}

/** What this browser keeps for the person signed in. The next person to sign in
 *  on it must never be shown the last one's tasks. */
function forgetPerson() {
  localStorage.removeItem('mh_token');
  sessionStorage.removeItem('mh_token');
  localStorage.removeItem(USER_CACHE_KEY);
  localStorage.removeItem('mh_tasks_cache');
}

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [subscription, setSubscription] = useState(null);
  const [loading, setLoading] = useState(true);
  const [unreachable, setUnreachable] = useState(false);

  useEffect(() => {
    if (!user) return;
    try { localStorage.setItem(USER_CACHE_KEY, JSON.stringify(user)); } catch { /* optional */ }
  }, [user]);

  const loadSubscription = useCallback(async () => {
    try {
      const sub = await loadSubscriptionRaced();
      setSubscription(sub);
    } catch {
      setSubscription(null);
    }
  }, []);

  // Back from "Continue with Google": swap the one-time code for a sign-in.
  const [googleDone, setGoogleDone] = useState(() => {
    try { return !new URLSearchParams(window.location.search).get('google_code'); } catch { return true; }
  });
  useEffect(() => {
    if (googleDone) return;
    const params = new URLSearchParams(window.location.search);
    const code = params.get('google_code');
    params.delete('google_code');
    const qs = params.toString();
    window.history.replaceState({}, '', window.location.pathname + (qs ? `?${qs}` : '') + window.location.hash);
    api.googleExchange(code)
      .then((res) => {
        const tok = res?.token || res?.access_token;
        if (tok) { localStorage.setItem('mh_token', tok); sessionStorage.removeItem('mh_token'); }
      })
      .catch(() => {
        const p2 = new URLSearchParams(window.location.search);
        p2.set('google_error', 'expired');
        window.history.replaceState({}, '', `${window.location.pathname}?${p2}${window.location.hash}`);
      })
      .finally(() => setGoogleDone(true));
  }, [googleDone]);

  useEffect(() => {
    if (!googleDone) return undefined;
    const token = localStorage.getItem('mh_token') || sessionStorage.getItem('mh_token');
    if (!token) {
      setLoading(false);
      return undefined;
    }
    let done = false; // set true on timeout, unmount, or after session load finishes
    // No answer isn't "signed out": an update going out, a tunnel or a slow
    // connection used to throw the sign-in away. Carry on as the same person.
    const carryOn = () => {
      const last = cachedUser();
      if (last) setUser(last);
      else setUnreachable(true);
    };
    const t = window.setTimeout(() => {
      if (done) return;
      done = true;
      carryOn();
      setLoading(false);
    }, 20000);

    (async () => {
      try {
        const u = await api.me();
        if (done) return;
        window.clearTimeout(t);
        setUser(u);
        // Never await — can hang on Stripe; race inside loadSubscription caps wait time
        void loadSubscription();
      } catch (err) {
        if (done) return;
        window.clearTimeout(t);
        if ([401, 404, 422].includes(err?.status)) forgetPerson();
        else carryOn();
      } finally {
        if (!done) {
          done = true;
          window.clearTimeout(t);
          setLoading(false);
        }
      }
    })();

    return () => {
      done = true;
      window.clearTimeout(t);
    };
  }, [loadSubscription, googleDone]);

  // Handle token expiry mid-session
  useEffect(() => {
    const handleExpiry = () => {
      forgetPerson();
      setUser(null);
      setSubscription(null);
    };
    window.addEventListener('mh-session-expired', handleExpiry);
    return () => window.removeEventListener('mh-session-expired', handleExpiry);
  }, []);

  // Accounts marked "Don't count" in the admin panel: this browser stops
  // sending website and /plan counts (stays set after signing out).
  useEffect(() => {
    if (!user) return;
    try {
      if (user.no_stats) localStorage.setItem('mh_no_stats', '1');
      else localStorage.removeItem('mh_no_stats');
    } catch { /* ignore */ }
  }, [user]);

  // Clear #register / #login from the URL after successful sign-in
  useEffect(() => {
    if (user && window.location.hash) {
      window.location.hash = '';
    }
  }, [user]);

  const login = async (email, password, remember = true) => {
    const res = await api.login(email, password);
    const token = res?.token || res?.access_token;
    const u = res?.user;
    if (!token) {
      throw new Error('Login succeeded but no token was returned.');
    }
    if (remember) {
      localStorage.setItem('mh_token', token);
      sessionStorage.removeItem('mh_token');
    } else {
      sessionStorage.setItem('mh_token', token);
      localStorage.removeItem('mh_token');
    }
    const resolvedUser = u || (await api.me());
    if (!resolvedUser) {
      throw new Error('Login succeeded but account data could not be loaded.');
    }
    setUser(resolvedUser);
    void loadSubscription();
    return resolvedUser;
  };

  const register = async (name, email, password) => {
    const res = await api.register(name, email, password);
    const token = res?.token || res?.access_token;
    const u = res?.user;
    if (!token) {
      const keys = res && typeof res === 'object' ? Object.keys(res).join(', ') : typeof res;
      throw new Error(
        `Registration response missing token. Received keys: [${keys || 'none'}]. ` +
        'This usually indicates the frontend hit the wrong endpoint/service (HTML or non-auth JSON) ' +
        'instead of the API /auth/register route.'
      );
    }
    localStorage.setItem('mh_token', token);
    const resolvedUser = u || (await api.me());
    if (!resolvedUser) {
      throw new Error('Account was created but profile loading failed.');
    }
    setUser(resolvedUser);
    void loadSubscription();
    return resolvedUser;
  };

  // Sign in with a session the server handed out (first email verification).
  const signInWithToken = (token, u) => {
    if (!token || !u) return;
    localStorage.setItem('mh_token', token);
    sessionStorage.removeItem('mh_token');
    setUser(u);
    void loadSubscription();
  };

  const logout = () => {
    forgetPerson();
    setUser(null);
    setSubscription(null);
  };

  const refreshSubscription = () => loadSubscription();

  return (
    <AuthContext.Provider value={{ user, setUser, subscription, loading, unreachable, login, register, signInWithToken, logout, refreshSubscription }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  return useContext(AuthContext);
}
