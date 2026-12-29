# Releasing to Docker Hub

Only the owner releases. Creating a tag on `main` makes GitHub build and check the image;
nothing is uploaded until the owner has read the result and approved it. Never build and
push an image from a PC or a Pi, where private settings or edited files could slip in.

## On hold

The owner paused this on 2026-12-29, so nothing is on Docker Hub. Creating a tag does not start
a release, and Docker only builds from source. To switch it back on:

1. In `.github/workflows/release.yml`, replace the `workflow_dispatch:` line with the two lines
   commented out below it, and remove the "PAUSED" note.
2. Do the setup below, then make the first release. `compose.yaml` must not name the published
   image before it exists.
3. In `compose.yaml`, replace the `image:` and `pull_policy:` lines of `stateside-time` with
   `image: mullaneywt/stateside-time:${STATESIDE_TIME_VERSION:-latest}`, and keep `build: .`.
   People can then run `docker compose pull`, or go on building with `up -d --build`.
4. Describe both ways under "Updating" in `SETUP.md`, add `STATESIDE_TIME_VERSION` to
   `.env.example`, and remove the notes that this is on hold here, in `README.md` and in `CLAUDE.md`.

## Setting it up, once

Do these in order. The approval rule must exist before the token does.

1. On GitHub, open **Settings → Environments → New environment** and name it `release`.
   Tick **Required reviewers**, add yourself, and save. Leave **Prevent self-review** off, or
   nobody can approve. Under **Deployment branches and tags** choose **Selected branches and
   tags** and add the tag rule `v*`.
2. Import `.github/rulesets/protect-release-tags.json`, so that only an administrator can
   create, move or delete a release tag (`.github/rulesets/README.md` says how).
3. On Docker Hub, create a public repository named `stateside-time`. Paste in the text at the
   end of this file as its description. Leave immutable tags off: they can't be deleted, and
   a release with something private in it has to be removable.
4. On Docker Hub, open **Account settings → Personal access tokens** and make a **Read & Write**
   token with an expiry date. It can write to every repository in the account, so use it for
   nothing else.
5. In the `release` environment on GitHub, add it as a secret named `DOCKERHUB_TOKEN`. It
   belongs there and not in the repository's secrets, which don't wait for approval.

## Each release

1. On `dev`, set `VERSION` near the top of `server.py`. Test on the Pi.
2. Merge `dev` into `main` with a merge commit, and wait for the checks to pass.
3. On GitHub, open **Releases → Draft a new release**. Create a tag that is `v` and the
   version, such as `v0.1.0`, with **`main`** as its target. Publish the release.
4. Under **Actions**, open the "Release to Docker Hub" run. Its summary lists the files in each
   image. There should be four: `LICENSE`, `THIRD-PARTY.txt`, `index.html` and `server.py`.
5. Choose **Review deployments**, then approve. The image is uploaded under its version and
   as `latest`.
6. Update the Pi from the published image and check the page.

People who run the image get security fixes to Python and Alpine only through a new release.
Aim for one a month when Dependabot has updated the base image, and sooner for a serious fix.

## If something private was published

Delete the tag on Docker Hub straight away, and `latest` too if it is the same image. That
stops new downloads, but not copies already made, so treat the information as public: replace
any password or key. Then release a fixed version under a new number.

## Description for Docker Hub

> The exact time from a machine with a good clock, such as a Raspberry Pi with a GPS receiver:
> local time and UTC, every U.S. time zone on a map, and a world globe with your own cities.
>
> **The image alone can't tell whether the clock is synchronized.** It shows the host's clock.
> chrony and gpsd run on the host, and a small service there passes their status to the
> container. Without it the page works, but says it can't confirm the clock is synchronized.
> The setup guide has the steps: https://github.com/mullaneywt/stateside-time/blob/main/SETUP.md
>
> To try it: `docker run --rm -p 8080:8080 -e TIME_SOURCE=local mullaneywt/stateside-time`,
> then open http://localhost:8080.
>
> There is no login and no encryption. Keep it on a network you trust. With a GPS receiver
> the page shows its position unless `HIDE_POSITION` is set.
>
> For PCs (amd64) and Raspberry Pi (arm64 and arm/v7).
