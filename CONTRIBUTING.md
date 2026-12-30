# Contributing

Bug reports and small fixes are welcome.

## Report a bug

[Open an issue](https://github.com/theshajha/slot/issues/new/choose). Add what `slot status` and `slot why` print, and what you ran. Check them for private folder names first, because issues are public.

Found a security problem? Use [private reporting](https://github.com/theshajha/slot/security/advisories/new).

## Change the code

1. For anything bigger than a fix, open an issue first so we agree on it before you write it.
2. Fork the repo and make a branch.
3. Run the tests. They take about two minutes and need no installs:

   ```bash
   /usr/bin/python3 -m unittest discover tests
   ```

4. If you touched how jobs start, wait or get closed, run the stress test too. Only the runaway job (99) should be closed:

   ```bash
   /usr/bin/python3 tests/stress.py --runaway
   ```

5. Open a pull request. GitHub runs the tests again on a Mac.

You can try your copy without touching the Slot you use every day. Give it its own folder and a small limit:

```bash
SLOT_STATE=/tmp/slot-dev SLOT_KEPT=/tmp/slot-dev/slot.py SLOT_GB=1 ./slot.py run -- npm test
```

Add a line to [CHANGELOG.md](CHANGELOG.md) if people will notice your change. Write what it does for them.

## Release a version

1. In one pull request, set `VERSION` in `slot.py` and `version` in `package.json`, and give the changelog a heading like `## 0.3.0 (15 January 2027)`. A test fails if they differ.
2. Merge it, then push the tag:

   ```bash
   git tag v0.3.0 && git push origin v0.3.0
   ```

3. GitHub runs the tests on that tag and publishes the release with the notes from the changelog. Then it moves the `stable` branch to that version, which is what people get when they clone. npm gets the new version in the same run, and the [Homebrew tap](https://github.com/theshajha/homebrew-tap) picks it up within six hours.

The middle number goes up for new features and changed defaults. The last one goes up for fixes.

## Rules the code keeps

- **Waiting is normal. Closing is an emergency.** Below the limit, nothing is ever closed.
- **The agent is always told** when Slot closes a job, and that its code did not fail.
- **If Slot breaks, the job still runs.**
- **One file, no packages.** It runs on the Python 3.9 that comes with Apple's command line tools.
- **It sends nothing anywhere.** No analytics, no update checks.

## Where things are

| File | What it holds |
|---|---|
| `slot.py` | Everything. `may_start`, `emergency` and `forecast` make the decisions and have no side effects, so start there |
| `SETUP.md` | What a coding agent follows to set Slot up for someone. Change it when a command or a setting changes |
| `slot-chrome` | A link to `slot.py`. Under this name it starts your normal Chrome through Slot |
| `package.json`, `npm/slot.sh` | The npm package. The script starts `slot.py` on a Mac and just runs the command elsewhere |
| `tests/test_slot.py` | Tests for the decisions, then for real processes |
| `tests/stress.py` | Pretend agents fighting over 1 GB |
