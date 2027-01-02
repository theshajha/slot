# Changelog

What changed in each version of Slot, newest first. Every version is also a [release on GitHub](https://github.com/theshajha/slot/releases).

## 0.5.0 (2 January 2027)

See which job is making your Mac hot.

- **New:** `slot status` shows how many cores each job uses, next to its memory and time.
- **New:** when one job keeps more than half the cores busy for five minutes, you get a Mac notification and its agent is told. Slot doesn't slow or stop the job. `SLOT_NOTIFY=0` turns the notification off.

## 0.4.1 (30 December 2026)

The npm package has a new name.

- **Fixed:** the npm package is called `@theshajha/slot`. npm turned down the first name because another package has almost the same one. If you use Homebrew or a clone, nothing changes for you.

## 0.4.0 (30 December 2026)

Install it with npm or Homebrew, and let one agent run a swarm.

- **New:** `npm install -g @theshajha/slot` or `brew install theshajha/tap/slot`. You no longer need to clone the repo.
- **New:** put `slot run --` in a project's scripts. On a Mac the jobs take turns. On Linux and GitHub Actions the command just runs.
- **Fixed:** when one agent starts many helpers, each of them hears that the line is busy or that its job was closed. Only the first one used to hear it.
- **Fixed:** an agent started with `slot run` no longer takes a turn itself. Its jobs used to skip the line.

## 0.3.0 (30 December 2026)

Better at counting, fairer in line, and ready for package managers.

- **New:** once a job has waited three minutes, later jobs can't pass it any more. Big jobs used to give up while small ones kept going first.
- **New:** when one job needs more than all jobs may share, Slot says so and names the limit that would fit.
- **Changed:** Slot keeps the memory a job usually needs free until that job ends. Slow builds no longer pile up. Fewer jobs run at once because of it.
- **Changed:** looking at memory is about 250 times faster, so Slot itself takes much less of your processor.
- **Fixed:** browsers keep taking turns after you update or move Slot. Run `slot install` once to get this.
- **Fixed:** the light was sometimes green when the limit was already full.
- **Fixed:** `slot-chrome` works through any kind of link.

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
