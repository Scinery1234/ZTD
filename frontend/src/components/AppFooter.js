import React from 'react';
import './AppFooter.css';

/*
 * The signed-in app's footer. The marketing pages and the login screen link to
 * Privacy and Terms, but once you were inside the app there was no way back to
 * them — or to About or Help. Opens in a new tab so following a link never
 * throws away whatever you were in the middle of.
 */
const LINKS = [
  { href: '/help.html', label: 'Help' },
  { href: '/about.html', label: 'About' },
  { href: '/privacy.html', label: 'Privacy' },
  { href: '/terms.html', label: 'Terms' },
];

export default function AppFooter({ showTour = false }) {
  return (
    <footer className="app-footer">
      <nav className="app-footer__links" aria-label="About this app">
        {LINKS.map((l, i) => (
          <React.Fragment key={l.href}>
            {i > 0 && <span className="app-footer__dot" aria-hidden="true">·</span>}
            <a href={l.href} target="_blank" rel="noopener noreferrer">{l.label}</a>
          </React.Fragment>
        ))}
        {showTour && (
          <>
            <span className="app-footer__dot" aria-hidden="true">·</span>
            <button type="button" className="app-footer__tour"
              onClick={() => window.dispatchEvent(new Event('mh:start-tour'))}>
              Take the tour
            </button>
          </>
        )}
      </nav>
      <p className="app-footer__copy">© {new Date().getFullYear()} happen</p>
    </footer>
  );
}
