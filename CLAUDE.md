# Stateside Time: working notes for Claude

A page that shows the exact time (local and UTC, a U.S. time zone map, a world globe
with the user's own cities), and a small server that gives it the time from a machine
with a good clock, normally a Raspberry Pi with a GPS receiver.

## Who is responsible for what

Claude is responsible for:

- **Security** of the project. Find and fix problems without being asked.
- **The codebase**: design, functionality, logic, UI/UX, accessibility.
- **Operational bugs and UI issues**: find and fix them.
- **The repository and the Docker build**: keep the build and scans passing.
- **GitHub settings**: evaluate them against best practice and prepare what the owner
  needs to apply.
- **Docs and credits**: keep `README.md`, `SETUP.md`, `SECURITY.md` and
  `THIRD-PARTY.txt` true as things change.
- **Honest reporting**: test before calling something done, and say what was not tested.

The owner keeps:

- **`main`**. It is restricted: Claude never pushes to it or merges into it, by any
  route. Only the owner can lift this, in their own words in chat.
- **Publishing** to PyPI, Docker Hub or any other registry. The owner chose Docker Hub only
  (2026-12-29), then paused it the same day; PyPI waits. Claude prepares releases but never creates a `v…` tag, approves a
  release or handles the Docker Hub token. `RELEASING.md` has the steps.
- **GitHub account and repository settings**, and anything on the real Pi: the owner
  applies or approves them.
- Any choice that needs a human decision.

## Branches

- Work on `dev`. Push to it freely when no human interaction or decision is needed.
- When `dev` is ready, tell the owner. They merge it into `main` with a merge commit
  (not squash, so the two branches stay in step).
- Never bypass the local `pre-push` guard (`--no-verify`) or the branch rules.

## Readable code (standing rule from the owner)

"As reasonable, make all code/html readable by human maintainers. Provide adequate
commentary so a maintainer can understand what's going on. Keep class, variable,
function, and method names meaningful to a human maintainer."

In practice:

- Names say what the thing is: `trueTimeMinusTicker`, not `base`; `makeElement`, not `el`.
  No one-letter names outside tiny loops and plain x/y/z geometry.
- Every file starts with what it is and how it is laid out. Every section and every
  function that isn't obvious gets a comment saying why and how, not restating the line.
- HTML: each region is introduced by a comment; ids and classes are full words
  (`check-verdict`, `daylight-row`).
- Embedded data and minified third-party libraries are labelled where they sit and are
  not rewritten. Their short keys (`tz`, `co`, `H`) are explained beside them.
- The saved-list format in the browser uses full words too (`name`, `region`,
  `timeZone`, `latitude`, `longitude`, `city`, `abbreviation`). The owner allowed
  renaming these while the project is young (2026-12-28). A list saved under other keys
  is not understood and the visitor gets the starting list, so once the project has
  real users, ask before renaming them again.

## Personal data (standing rule from the owner)

This repository is public, so the owner's coordinates, location data, network addresses,
passwords and keys must never reach it: not in files, sample data, commit messages, issues
or pull requests. Anything pushed is public at once, and deleting it later leaves it in the
history.

- Run `python tools/check-personal-data.py` before every push. "Build and test" runs it too, but
  only after the push. It can't judge images or prose, so read those.
- Satellite numbers and directions, precision figures and ECEF figures count as location data,
  because with the time they narrow down where the receiver is. Everything of that kind in
  `tests/pi-output` is made up, and must stay so.
- If personal data is found, tell the owner at once and propose how to remove it.

## Rules for the code

- `index.html` is the whole page: one file, no build step, nothing fetched at run time
  except the time. It must work offline on a Pi.
- `server.py` uses only Python's standard library and must run on Python 3.11
  (Raspberry Pi OS). Keep it in Python; the owner doesn't work in Go.
- chrony runs on the host, never in the container. The container reads the status file
  written by `stateside-time-status.service`.
- The web server's port must stay the user's choice (`--port`, `HTTP_PORT`,
  `HTTPS_PORT`, `HTTP_REDIRECT_PORT`).
- HTTPS is optional, through the Caddy container. Plain HTTP must keep working.
- The page is an original design. Don't copy another site's name, branding, art or text.
- All time zone math goes through `Intl.DateTimeFormat` with IANA zone names, so each
  country's own summer-time rules apply. Never hard-code offsets or changeover dates.
- Anything embedded from elsewhere needs its licence recorded in `THIRD-PARTY.txt`.
  Downloading something new needs the owner's go-ahead first.
- The "Time source" page shows the GPS position by default. `HIDE_POSITION` (or
  `--hide-position`) has three levels: `no` shows everything; `yes` drops the position and
  satellite numbers and makes directions approximate, with shifts that never change (changing
  ones average out); `all` gives nothing about the satellites, not even how many there are.
  An unknown value means `all`. The server does the removing; it must never become something
  a visitor can switch from the browser. Before adding any GPS figure to `/api/status`, ask
  whether it helps work the position out, and leave it out of `all` unless it plainly doesn't.
- `STATUS_PAGE=no` (or `--status-page no`) turns the Time source view off: the server stops answering
  `/api/status`, and the page hides the link. An unknown value means `no`. `TIME_SOURCE=internet` always turns it off.
- The public demo on GitHub Pages is `index.html` with its host's own time and the Time source view off, made
  by `tools/build-demo.py`; `DEMO.md` has the steps. The owner turns it on and off. Never put a
  receiver's data in it.
- Follow the usage policies of every outside service we use, and ask it for as little as the job
  needs (standing rules from the owner, 2026-12-29). Read the current terms before adding one, and
  say so when they are unclear. Any new request to someone else's server needs a limit, a pause
  while the page is hidden, and longer waits after failures, as in `recheckIfStale`.
- `/api/status` answers only under names no outsider can own (`is_familiar_name` in `server.py`),
  so that a website can't point its own name at the Pi and read the position through a
  visitor's browser. Never add an ending that can be registered on the internet to
  `LOCAL_NAME_ENDINGS`. Any new reply that holds private data needs the same check.
- gpsd, like chrony, runs on the host. The container reads the `gps` and `sources`
  files that `stateside-time-status.service` writes beside `tracking`.
- The server has no login and no encryption of its own, by design. It is for a trusted
  network. Don't add features that assume it is safe on the open internet.

## Editing and testing

- `index.html` has very long lines (embedded map data, libraries and an image). Don't
  read it whole. Search for the exact text, then replace it with a script that checks
  the text occurs exactly once.
- The page's own script begins with a numbered table of contents; keep it in step when
  adding or moving a section.
- After editing the page, extract the last `<script>` and run `node --check` on it.
- Run `python -m unittest discover tests` after changing how `server.py` reads chrony or gpsd.
  `tests/pi-output` is output from the real Pi, with anything that shows its location replaced.
- Run locally: `python server.py --port 8124 --bind 127.0.0.1` (the `stateside-time-local`
  entry in `.claude/launch.json`), and check in a browser at desktop and phone width,
  light and dark.
- Docker is not installed on the owner's PC. The GitHub Actions workflow
  (`.github/workflows/build.yml`) is how the containers get tested: after pushing to
  `dev`, wait for "Build and test" and "Code scanning" and fix what fails.
- Build actions and base images are pinned to exact versions. Dependabot proposes
  updates against `dev`.

- While Docker Hub is paused, `compose.yaml` only builds from source and must never download an image
  under our name. Once images are published nobody can edit them, so anything a user may need to change must be a setting, not an edit.

## Not yet tested

- `.github/workflows/demo.yml` has never run: it is skipped until the owner turns GitHub Pages on.

- `.github/workflows/release.yml` has never run: it is paused, and needs the owner's setup and a tag. The image
  check it relies on (`tools/check-image.sh`) runs on every push, on emulated Pi processors.

- The owner's Pi (Debian 12, chrony 4.3, gpsd 3.22, u-blox 7 with PPS) runs the Docker setup
  and the status service, and the Time source page shows its data (2026-12-29). Not run on a
  Pi: `stateside-time.service` (the setup without Docker), HTTPS, `HIDE_POSITION`, and
  `tools/pi-check.sh`.
- That Pi's gpsd reports latitude and longitude as exactly 0. `server.py` then works the
  position out from gpsd's ECEF figures; the sum agrees with the Pi's own `gpsmon`
  to under a centimetre, but the page itself has not yet been seen doing it on the Pi.
- No fix, no satellites, and an unplugged receiver are tested only by altering the Pi's
  output (`tests/`), not by unplugging anything. Other receivers and gpsd versions are untested.
- The timing jitter added by the HTTPS front end has not been measured.
- The owner uses the page on a real Android phone (Chrome, 360 CSS pixels wide, 2026-12-29).
  Phone layout changes are otherwise checked only in desktop Chromium imitating phones
  320 to 412 pixels wide. No iPhone, and no sleep/wake test on a real phone.
- The home screen icon (`apple-touch-icon`, a picture held in the page itself) has not been tried
  by adding the page to a real phone's home screen.
