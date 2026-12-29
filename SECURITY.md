# Security

## Reporting a problem

Please report it privately: on the repository's **Security** tab choose
**Report a vulnerability**
(https://github.com/mullaneywt/stateside-time/security/advisories/new).
Don't open a public issue for something that could be misused. This is a small
project with one maintainer, so expect a reply within about a week.

Only the latest commit on `main` is supported. `python3 server.py
--version` or the first line of the container's log shows the version.

## What is and isn't a vulnerability here

By design the server has **no login and no encryption of its own**, and is meant for a
network you trust (see "Keeping it private" in `SETUP.md`). Anyone who can reach it can
read the page and the time. That is not a vulnerability.

These are:

- making the server read or serve anything other than `index.html`, `/api/time` and
  `/api/status`
- getting the GPS position, or the satellites' numbers or exact directions, out of a server started with
  `--hide-position`. (That its approximate directions still give away the area is known;
  `SETUP.md` says how much.)
- getting `/api/status` to answer at all on a server started with `--status-page no`
- getting `/api/status` to answer a browser under a website name the owner hasn't allowed
- crashing it, hanging it, or tying it up from a single client
- getting the page to run script or show content that didn't come from `index.html`
- making the page show a wrong time while saying it is right
- escaping the container, or anything the container can do to the host
