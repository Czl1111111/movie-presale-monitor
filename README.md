# Cinema presale email monitor

A small Python standard-library monitor for one movie at one Maoyan cinema.
The film, cinema, email addresses and credentials are provided only through
GitHub Actions secrets. No real target configuration belongs in this repository.

## Behaviour

- Checks every five minutes at minutes 2, 7, 12, etc. GitHub scheduling is best
  effort: jobs can be delayed or dropped. This is not a guarantee of instant notice.
- Confirms the exact cinema and movie identifiers and future purchasable sessions.
  Unrecognised responses cause a failed run rather than a false "not on sale" result.
- Saves first detection before attempting email, retries a failed delivery on the
  next run, then saves successful delivery and disables its own workflow.
- Only opaque random state filenames and detection/delivery timestamps are public.
  All real target and contact details remain in secrets; logs omit response bodies.
- An email accepted by SMTP is not proof of inbox delivery. Check the test email,
  including spam. In the rare case SMTP accepted a message but confirmation or the
  subsequent state write failed, retry may duplicate it; Message-ID is stable.
- Public repositories using standard GitHub-hosted runners have free compute under
  GitHub's current policy. This workflow uses no paid runners, artifacts, or caches.
  Public repository schedules may be disabled after 60 days of repository inactivity.
- Ticket-platform access must be tested from the hosted runner. A working local
  connection does not prove the cloud IP is accepted. No login/captcha bypass is used.

## Setup

Create the following **repository secrets**:

- `MONITOR_CONFIG`: JSON containing `movie_id`, `movie_name`, `cinema_id`,
  `cinema_name`, `city_id`, `smtp_host`, `smtp_port`, `smtp_user`, `recipient`, and
  a new random 32-character lowercase hex `monitor_key`. Numeric fields are integers.
- `SMTP_PASSWORD`: the mail provider's client authorization code, not login password.

Run the workflow manually in `test` mode to verify ticket data and send a clearly
labelled test email. Then set repository variable `MONITOR_ENABLED` to `true`.
Neither fork pull requests nor external code changes trigger this workflow.
Workflow permissions are needed to save its timestamp marker and disable itself.
Do not delete `state/` or change `monitor_key` unless starting a new alert.

Disable the workflow in GitHub Actions to stop. Consult failed runs if it stops
receiving valid ticket data or SMTP is rejected. To replace exposed credentials,
revoke the old mail authorization code and update the `SMTP_PASSWORD` secret.

## Verify

`python3 -m unittest -v test_monitor.py`

Tests use synthetic examples and mock delivery; they do not send email.

References: [GitHub schedules](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule),
[GitHub Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions).
