# Branch rules

These files are copies of the rules for GitHub to enforce; GitHub does not read them
from here. To apply one: repository **Settings → Rules → Rulesets → New ruleset →
Import a ruleset**, and choose the file.

- `protect-main.json`: `main` can't be pushed to directly, force-pushed or deleted. It
  changes only through a pull request whose "Build and test" checks pass.
- `protect-release-tags.json`: only an administrator can create, move or delete a release tag
  (`v…`), because creating one starts a release to Docker Hub once that is switched on.
- `protect-dev.json`: `dev` can't be force-pushed or deleted.
