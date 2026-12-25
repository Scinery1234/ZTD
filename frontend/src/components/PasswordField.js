import React, { useState } from 'react';

/** A password box with a "Show" button, so it only needs typing once. */
export default function PasswordField({ id, value, onChange, placeholder, autoComplete }) {
  const [show, setShow] = useState(false);
  return (
    <div className="auth-field">
      <label htmlFor={id}>Password</label>
      <div className="auth-password">
        <input
          id={id}
          type={show ? 'text' : 'password'}
          value={value}
          onChange={onChange}
          placeholder={placeholder}
          autoComplete={autoComplete}
          autoCapitalize="none"
          spellCheck="false"
          required
        />
        <button type="button" className="auth-show-btn" onClick={() => setShow((s) => !s)}
          aria-pressed={show} aria-label={show ? 'Hide password' : 'Show password'}>
          {show ? 'Hide' : 'Show'}
        </button>
      </div>
    </div>
  );
}
