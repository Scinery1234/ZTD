/** Offline / fallback when GET /api/stripe/tiers fails (CORS, wrong URL, etc.) */
export const DEFAULT_TIERS = {
  free: {
    name: 'Free',
    price: 0,
    max_tasks: 10,
    features: [
      'Up to 10 active tasks',
      'Hats, goals and Timebox',
      'All AI coaches',
      '3 Loose Threads',
      '30 days of history',
    ],
  },
  pro: {
    name: 'Pro',
    price: 9,
    max_tasks: null,
    features: [
      'Unlimited tasks',
      'Focus timer',
      'Export to CSV or JSON',
      '10 Loose Threads',
      '90 days of history',
    ],
  },
  premium: {
    name: 'Premium',
    price: 19,
    max_tasks: null,
    features: [
      'Everything in Pro',
      'Natural voice, 1 hour a week',
      'Calendar sync',
      'Task notes',
      "Today's wins and analytics",
      'Unlimited Loose Threads and full history',
    ],
  },
};

export function mergeTiersFromApi(data) {
  if (!data || typeof data !== 'object') {
    return { free: { ...DEFAULT_TIERS.free }, pro: { ...DEFAULT_TIERS.pro }, premium: { ...DEFAULT_TIERS.premium } };
  }
  return {
    free: { ...DEFAULT_TIERS.free, ...data.free },
    pro: { ...DEFAULT_TIERS.pro, ...data.pro },
    premium: { ...DEFAULT_TIERS.premium, ...data.premium },
  };
}
