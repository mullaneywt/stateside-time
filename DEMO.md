# The public demo

The demo is this project's page on GitHub Pages, for people who want to try it before
setting up a Raspberry Pi. It has been online since 2026-12-29, at
https://mullaneywt.github.io/stateside-time/

GitHub Pages only hands out files. `server.py`, chrony and gpsd don't run there, so:

- The clocks are real, but take their time from the "Date" that GitHub Pages puts on its own
  replies instead of a GPS receiver, and are less exact. The demo contacts nobody but GitHub.
- There is no Time source link, because there is no receiver to report on.

`tools/build-demo.py` changes those two settings in `index.html`, so the demo is always the
same page.

## Staying within GitHub's terms

GitHub Pages is meant for showing projects like this one, and may not be used to run an online
business or take passwords or card numbers. It has a soft limit of 100 GB of traffic a month,
which is about 100,000 visits. The page asks for the time with at most ten small requests when
it opens and every 30 minutes, none while it is out of sight, and backs off when there is no answer.
See [GitHub Pages limits](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits).

## Turn it on (the owner, once; done 2026-12-29)

This makes the demo public at once.

1. Merge `dev` into `main`, so that `main` has `.github/workflows/demo.yml`.
2. Open the repository's **Settings > Pages**. Under **Build and deployment**, set **Source**
   to **GitHub Actions**. Don't pick "Deploy from a branch": that would publish the
   repository's own files instead of the demo.
3. Open **Actions > Public demo > Run workflow**, leave the branch as `main`, and run it.

Every merge into `main` while Pages is on updates the demo by itself. While
Pages is off, the workflow is skipped.

## Turn it off

In **Settings > Pages**, open the menu beside the site's address and choose **Unpublish site**.
The next change to `main` publishes it again, unless you also open **Actions > Public demo**
and choose **Disable workflow** from its menu.

## Look at it on your own computer

    python tools/build-demo.py
    python -m http.server 8125 --bind 127.0.0.1 --directory demo-site

Then open http://127.0.0.1:8125.

## Good to know

- All GitHub Pages sites of one account share an address, and so share what they save in a
  browser. Another site at `mullaneywt.github.io` could read or change a visitor's saved
  cities and theme for the demo.
- GitHub Pages doesn't let a site choose its own headers, so the demo can't forbid other
  sites from showing it in a frame, as `server.py` does. It has no login and nothing private.
