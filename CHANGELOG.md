# Changelog

What changed in each version of Slot, newest first. Every version is also a [release on GitHub](https://github.com/theshajha/slot/releases).

## 0.2.0 (30 December 2026)

Half your Mac, and an agent that sets Slot up for you.

- **New:** paste one line to your coding agent. It follows [SETUP.md](https://github.com/theshajha/slot/blob/main/SETUP.md), asks you a few questions and sets Slot up for your Mac.
- **New:** `slot limit` shows or sets the most memory heavy jobs may use.
- **New:** Slot notices when jobs keep waiting while your Mac has memory to spare, and suggests a higher limit.
- **Changed:** heavy jobs may now use up to half of your Mac's memory. It was a third.
- **Changed:** installs follow the `stable` branch, which only holds released versions.
- **Changed:** `slot status` shows how many jobs waited in the last day, and for how long.

## 0.1.0 (30 December 2026)

First public version.

- **New:** browsers, tests and builds share one memory limit and take turns.
- **New:** agents see a green, yellow or red light before they start something heavy.
- **New:** Slot closes a job only in an emergency, and tells the agent why.
- **New:** works with Playwright's browsers, any command, and Claude Code hooks. macOS only.
