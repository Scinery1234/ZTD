"""
HTML email templates for happen transactional emails.
All CSS is inlined for maximum email client compatibility.
"""
import html

_BASE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta http-equiv="X-UA-Compatible" content="IE=edge" />
  <title>{subject}</title>
</head>
<body style="margin:0;padding:0;background-color:#0d0802;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','Inter',Helvetica,Arial,sans-serif;-webkit-font-smoothing:antialiased;">
  <table width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color:#0d0802;padding:48px 16px;">
    <tr>
      <td align="center">
        <table width="520" cellpadding="0" cellspacing="0" border="0" style="max-width:520px;width:100%;">

          <!-- LOGO -->
          <tr>
            <td align="center" style="padding-bottom:32px;">
              <table cellpadding="0" cellspacing="0" border="0">
                <tr>
                  <td style="padding-right:10px;vertical-align:middle;">
                    <div style="width:36px;height:36px;border-radius:9px;background:linear-gradient(140deg,#f97316 0%,#fbbf24 100%);text-align:center;line-height:36px;">
                      <svg width="16" height="16" viewBox="0 0 13 13" fill="none" style="margin-top:10px;display:inline-block;vertical-align:middle;">
                        <polyline points="1.5,6.5 5,10 11.5,3" stroke="white" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>
                      </svg>
                    </div>
                  </td>
                  <td style="vertical-align:middle;">
                    <span style="font-size:22px;font-weight:800;color:#f97316;letter-spacing:-0.5px;">happen</span>
                  </td>
                </tr>
              </table>
            </td>
          </tr>

          <!-- CARD -->
          <tr>
            <td style="background-color:#1a1208;border:1px solid rgba(249,115,22,0.18);border-radius:18px;padding:44px 40px;">
              {body}
            </td>
          </tr>

          <!-- FOOTER -->
          <tr>
            <td align="center" style="padding-top:28px;">
              <p style="margin:0;font-size:11px;color:rgba(255,255,255,0.18);line-height:1.6;">
                © {year} happen &nbsp;·&nbsp;
                <a href="https://www.madehappen.com" style="color:rgba(249,115,22,0.4);text-decoration:none;">madehappen.com</a>
              </p>
              <p style="margin:6px 0 0;font-size:11px;color:rgba(255,255,255,0.12);">
                You're receiving this because you have a happen account.
              </p>
            </td>
          </tr>

        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def _year() -> int:
    from datetime import datetime
    return datetime.utcnow().year


def _btn(url: str, label: str) -> str:
    return (
        f'<table width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:28px 0 20px;">'
        f'<tr><td align="center">'
        f'<a href="{url}" style="display:inline-block;background:linear-gradient(135deg,#f97316,#d97706);'
        f'color:#ffffff;text-decoration:none;font-size:15px;font-weight:700;'
        f'padding:15px 40px;border-radius:10px;letter-spacing:-0.1px;'
        f'box-shadow:0 4px 16px rgba(249,115,22,0.35);">{label}</a>'
        f'</td></tr></table>'
    )


def _fallback_url(url: str) -> str:
    return (
        f'<p style="margin:20px 0 0;font-size:12px;color:rgba(255,255,255,0.25);'
        f'text-align:center;line-height:1.7;">'
        f'Or copy and paste this link into your browser:<br/>'
        f'<a href="{url}" style="color:rgba(249,115,22,0.6);word-break:break-all;">{url}</a>'
        f'</p>'
    )


def _divider() -> str:
    return '<table width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:28px 0;"><tr><td style="border-top:1px solid rgba(255,255,255,0.07);"></td></tr></table>'


# ── Verification email ────────────────────────────────────────────────────────

VERIFY_SUBJECT = "Verify your happen account"

def verify_html(name: str, verify_url: str, frontend_url: str) -> str:
    body = f"""
      <h1 style="margin:0 0 10px;font-size:24px;font-weight:800;color:#ffffff;letter-spacing:-0.4px;">
        Confirm your email
      </h1>
      <p style="margin:0 0 4px;font-size:15px;color:rgba(255,255,255,0.55);line-height:1.65;">
        Hi <strong style="color:rgba(255,255,255,0.8);">{name}</strong> — one quick step before you dive in.
        Click below to verify your email address and activate your account.
      </p>

      {_btn(verify_url, "Verify my email →")}

      <!-- Expiry note -->
      <table width="100%" cellpadding="0" cellspacing="0" border="0">
        <tr>
          <td style="background:rgba(249,115,22,0.07);border:1px solid rgba(249,115,22,0.15);
                     border-radius:10px;padding:12px 16px;text-align:center;">
            <p style="margin:0;font-size:12px;color:rgba(255,255,255,0.4);line-height:1.5;">
              ⏱ This link expires in <strong style="color:rgba(255,255,255,0.6);">24 hours</strong>.
              If you didn't create a happen account you can safely ignore this email.
            </p>
          </td>
        </tr>
      </table>

      {_fallback_url(verify_url)}
    """
    return _BASE.format(year=_year(), subject=VERIFY_SUBJECT, body=body, frontend_url=frontend_url)


# ── Welcome email ─────────────────────────────────────────────────────────────

WELCOME_SUBJECT = "You're in — welcome to happen 🎉"

def _feature_row(emoji: str, title: str, desc: str) -> str:
    return (
        f'<table width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-bottom:16px;">'
        f'<tr>'
        f'<td width="40" style="vertical-align:top;padding-top:2px;">'
        f'<div style="width:32px;height:32px;background:rgba(249,115,22,0.12);border-radius:8px;'
        f'text-align:center;line-height:32px;font-size:16px;">{emoji}</div>'
        f'</td>'
        f'<td style="padding-left:12px;vertical-align:top;">'
        f'<p style="margin:0 0 2px;font-size:14px;font-weight:700;color:rgba(255,255,255,0.88);">{title}</p>'
        f'<p style="margin:0;font-size:13px;color:rgba(255,255,255,0.42);line-height:1.55;">{desc}</p>'
        f'</td>'
        f'</tr>'
        f'</table>'
    )


def welcome_html(name: str, app_url: str, frontend_url: str) -> str:
    first = name.split()[0] if name else "there"
    body = f"""
      <!-- Hero -->
      <h1 style="margin:0 0 10px;font-size:26px;font-weight:800;color:#ffffff;letter-spacing:-0.5px;">
        Welcome, {first}! 🎉
      </h1>
      <p style="margin:0 0 32px;font-size:15px;color:rgba(255,255,255,0.5);line-height:1.65;">
        Your account is verified and ready. Here's a quick look at what you can do with happen:
      </p>

      <!-- Features -->
      {_feature_row("✅", "Natural language tasks", "Type &ldquo;Call Lisa tomorrow !urgent ~weekly&rdquo; — happen parses it instantly.")}
      {_feature_row("📅", "Timebox your day", "Drag tasks onto your daily calendar and see your day take shape.")}
      {_feature_row("🎩", "Hats — areas of life", "Group tasks by Work, Health, Personal, or any hat you create.")}
      {_feature_row("🧵", "Loose Threads", "A scratch pad for ideas that don't belong on a to-do list yet.")}

      {_divider()}

      <!-- CTA -->
      <p style="margin:0 0 4px;font-size:14px;color:rgba(255,255,255,0.45);text-align:center;">
        Ready to make things happen?
      </p>
      {_btn(app_url, "Open happen →")}

      <p style="margin:24px 0 0;font-size:13px;color:rgba(255,255,255,0.28);text-align:center;line-height:1.6;">
        Have feedback or hit a snag? Just reply to this email — it goes straight to the team.
      </p>
    """
    return _BASE.format(year=_year(), subject=WELCOME_SUBJECT, body=body, frontend_url=frontend_url)


# ── Daily routine reminders ───────────────────────────────────────────────────

def routine_subject(kind: str) -> str:
    return ("Ready to plan your day?" if kind == "morning"
            else "Time to wind down")


def routine_html(kind: str, name: str, open_url: str, unsubscribe_url: str,
                 frontend_url: str, today_count: int = 0) -> str:
    first = name.split()[0] if name else "there"
    if kind == "morning":
        title = f"Good morning, {first} ☀️"
        if today_count:
            lead = (f"You have {today_count} thing{'s' if today_count != 1 else ''} "
                    "on for today. Five minutes with your coach can turn that into "
                    "a plan that fits the energy you actually have.")
        else:
            lead = ("Five minutes with your coach can turn today into a plan that "
                    "fits the energy you actually have.")
        label = "Plan my day →"
    else:
        title = f"Evening, {first} 🌙"
        lead = ("A short reflection before bed: one thing that went OK, one thing "
                "that weighed on you, and another way of looking at it. About five minutes.")
        label = "Start my evening reflection →"
    body = f"""
      <h1 style="margin:0 0 10px;font-size:24px;font-weight:800;color:#ffffff;letter-spacing:-0.4px;">
        {title}
      </h1>
      <p style="margin:0;font-size:15px;color:rgba(255,255,255,0.6);line-height:1.65;">
        {lead}
      </p>
      {_btn(open_url, label)}
      <p style="margin:0;font-size:13px;color:rgba(255,255,255,0.3);text-align:center;line-height:1.6;">
        No pressure. Skipping a day is fine.
      </p>
      {_divider()}
      <p style="margin:0;font-size:12px;color:rgba(255,255,255,0.28);text-align:center;line-height:1.6;">
        You asked for this reminder in happen. Change the time in Account, or
        <a href="{unsubscribe_url}" style="color:rgba(249,115,22,0.6);">turn reminders off</a>.
      </p>
    """
    return _BASE.format(year=_year(), subject=routine_subject(kind), body=body, frontend_url=frontend_url)


# ── "Plan your year" (/plan) ──────────────────────────────────────────────────

def plan_email_html(name: str, plan: dict, year: int, claim_url: str, frontend_url: str) -> str:
    """The person's plan, as they wrote it. Everything they typed is escaped."""
    from html import escape as esc
    first = esc((name or "").split(" ")[0]) if name else ""
    rows = []
    for f in plan.get("focuses") or []:
        def line(label, value):
            if not value:
                return ""
            return (f'<tr><td style="padding:3px 12px 3px 0;vertical-align:top;font-size:13px;'
                    f'font-weight:700;color:rgba(255,255,255,0.5);white-space:nowrap;">{label}</td>'
                    f'<td style="padding:3px 0;font-size:14px;color:rgba(255,255,255,0.85);line-height:1.5;">{value}</td></tr>')
        step = f.get("first_step") or {}
        when = " · ".join(x for x in (step.get("date"), step.get("time")) if x)
        habit = esc(f.get("habit") or "")
        if habit and f.get("small"):
            habit += f' <span style="color:rgba(255,255,255,0.5);">(bad day: {esc(f["small"])})</span>'
        rows.append(
            f'<div style="margin:0 0 18px;padding:16px 18px;border-radius:12px;background:rgba(255,255,255,0.04);'
            f'border:1px solid rgba(249,115,22,0.25);">'
            f'<div style="font-size:11px;font-weight:800;letter-spacing:0.08em;text-transform:uppercase;color:#fb923c;">{esc(f.get("area") or "")}</div>'
            + (f'<div style="font-size:17px;font-style:italic;color:#ffffff;margin:6px 0 2px;">“{esc(f["aspiration"])}”</div>' if f.get("aspiration") else "")
            + (f'<div style="font-size:13px;color:rgba(255,255,255,0.5);margin:0 0 10px;">Why: {esc(f["why"])}</div>' if f.get("why") else "")
            + '<table cellpadding="0" cellspacing="0" border="0">'
            + line("Direction" if f.get("kind") == "intention" else "Goal", esc(f.get("focus") or ""))
            + line("Milestones", " → ".join(esc(m) for m in f.get("milestones") or []))
            + line(f"Habit ({esc(f.get('frequency') or 'daily')})", habit)
            + line("Hard days", esc(f.get("if_then") or ""))
            + line("First step", esc(step.get("text") or "") + (f' · {esc(when)}' if when else ""))
            + "</table></div>"
        )
    hello = f"Here’s your plan, {first}." if first else "Here’s your plan."
    body = f"""
      <h1 style="margin:0 0 10px;font-size:26px;font-weight:800;color:#ffffff;letter-spacing:-0.5px;">
        Your {year} plan 🎯
      </h1>
      <p style="margin:0 0 22px;font-size:15px;color:rgba(255,255,255,0.6);line-height:1.65;">
        {hello} Keep it somewhere you’ll see it. Missing a day isn’t failing: just start again with the small version.
      </p>
      {''.join(rows)}
      <p style="margin:6px 0 0;font-size:15px;color:rgba(255,255,255,0.6);line-height:1.65;">
        Want help keeping it going? happen can set this up for you: your goal, your habit, your first step on the
        calendar, and a gentle weekly check-in. It’s free to start.
      </p>
      {_btn(claim_url, "Set it up in happen →")}
      <p style="margin:0;font-size:12px;color:rgba(255,255,255,0.3);text-align:center;line-height:1.6;">
        You got this email because you asked for your plan at madehappen.com/plan.
        We won’t email you again unless you create an account.
      </p>
    """
    return _BASE.format(year=_year(), subject=f"Your {year} plan", body=body, frontend_url=frontend_url)


# ── 30-day Premium trial (from Plan your year) ───────────────────────────────

TRIAL_PASS_SUBJECT = "Your free month of happen Premium 🎉"
TRIAL_REMINDER_SUBJECT = "Your free Premium month ends in 3 days"


def _date(d) -> str:
    return f"{d.day} {d.strftime('%B %Y')}"


def trial_pass_html(name: str, ends, price_text: str, set_password_url, app_url: str,
                    frontend_url: str) -> str:
    first = html.escape((name or "there").split()[0])
    when = _date(ends)
    password = ""
    if set_password_url:
        password = f"""
      <p style="margin:0 0 4px;font-size:15px;color:rgba(255,255,255,0.65);line-height:1.65;">
        Your account is ready. Set a password so you can sign in on any device:</p>
      {_btn(set_password_url, "Set your password →")}
      <p style="margin:0 0 18px;font-size:12px;color:rgba(255,255,255,0.35);text-align:center;">
        This link works for 14 days. After that, use "Forgot password" on the sign-in page.</p>"""
    body = f"""
      <h1 style="margin:0 0 10px;font-size:26px;font-weight:800;color:#ffffff;letter-spacing:-0.5px;">
        Premium is yours, {first} 🎉</h1>
      <p style="margin:0 0 18px;font-size:15px;color:rgba(255,255,255,0.65);line-height:1.65;">
        You have happen Premium free until <strong style="color:#fff;">{when}</strong>.
        Your plan is already set up in happen: your goals, your habits and your first steps.</p>
      {password}
      {_feature_row("🎩", "Your hats", "Each area of your life, with its goals and tasks.")}
      {_feature_row("🧭", "AI coaches", "Plan your day, get unstuck, or think something through.")}
      {_feature_row("🔊", "Natural voice", "Have your coach read replies aloud.")}
      {_feature_row("📅", "Calendar sync", "Your steps and your meetings in one place.")}
      {_btn(app_url, "Open happen →")}
      {_divider()}
      <p style="margin:0;font-size:13px;color:rgba(255,255,255,0.45);line-height:1.6;">
        After {when}, Premium continues at {html.escape(price_text)} unless you cancel.
        We'll email you 3 days before. Cancel any time in happen under Account, then Manage billing.</p>
    """
    return _BASE.format(year=_year(), subject=TRIAL_PASS_SUBJECT, body=body, frontend_url=frontend_url)


def trial_reminder_html(name: str, ends, price_text: str, app_url: str, frontend_url: str) -> str:
    first = html.escape((name or "there").split()[0])
    when = _date(ends)
    body = f"""
      <h1 style="margin:0 0 10px;font-size:24px;font-weight:800;color:#ffffff;letter-spacing:-0.4px;">
        Your free month ends on {when}</h1>
      <p style="margin:0 0 14px;font-size:15px;color:rgba(255,255,255,0.65);line-height:1.65;">
        Hi {first}, a heads-up: your free month of happen Premium ends on
        <strong style="color:#fff;">{when}</strong>. After that, Premium continues at
        {html.escape(price_text)} on the card you added.</p>
      <p style="margin:0 0 4px;font-size:15px;color:rgba(255,255,255,0.65);line-height:1.65;">
        Happy to keep it? You don't need to do anything. Rather not? Cancel before {when}
        in happen under Account, then Manage billing, and you won't be charged.</p>
      {_btn(app_url, "Open happen →")}
    """
    return _BASE.format(year=_year(), subject=TRIAL_REMINDER_SUBJECT, body=body, frontend_url=frontend_url)
