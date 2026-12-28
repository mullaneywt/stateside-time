# Contributing

- Work happens on `dev`. `main` only changes through a pull request that the owner merges.
- Every push runs "Build and test" (the server on Python 3.11, the containers, the Pi
  image builds) and code scanning. A pull request needs them green.
- `index.html` is one self-contained file with no build step, and `server.py` uses only
  Python's standard library. Please keep both that way: the page has to work offline on
  a Raspberry Pi.
- Anything embedded from elsewhere (data, libraries, images) needs its licence recorded
  in `THIRD-PARTY.txt`.
- Security problems: see `SECURITY.md`, not a public issue.
