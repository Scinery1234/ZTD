import { DEFAULT_TIERS } from '../constants/tiers';

// "Choose Pro" on the home page links to /app#register?plan=pro. The choice is
// kept for this tab so it survives sign-up, including a trip to Google.
const KEY = 'mh_plan_choice';

export function getPlanChoice() {
  try {
    const p = sessionStorage.getItem(KEY);
    return p === 'pro' || p === 'premium' ? p : null;
  } catch { return null; }
}

export function setPlanChoice(plan) {
  try {
    if (plan === 'pro' || plan === 'premium') sessionStorage.setItem(KEY, plan);
    else sessionStorage.removeItem(KEY);
  } catch { /* ignore */ }
}

export const planLabel = (plan) => `${DEFAULT_TIERS[plan].name}, A$${DEFAULT_TIERS[plan].price} a month`;

/** Read the choice from the address when the page opens. Coming back from
 *  Google there's no hash, so an earlier choice is kept. */
export function readPlanFromHash() {
  const [path, query] = (window.location.hash || '').replace(/^#/, '').split('?');
  if (!path) return;
  setPlanChoice(path.toLowerCase() === 'register' ? new URLSearchParams(query || '').get('plan') : null);
}
